"""Timeline -> ffmpeg: stills with Ken Burns motion, clips, CFR normalization, xfade transitions, speed ramps,
J/L-cuts, transition whooshes, overlays, ducked SFX/music beds, loudness normalization."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import media_ops

MOTIONS = {"none", "zoom_in", "zoom_out", "pan_left", "pan_right"}
SPEED_RAMPS = {"none", "ramp_in", "ramp_out", "ease"}

TRANSITION_ALIASES = {
    "whip_left": "smoothleft",
    "whip_right": "smoothright",
    "whip_up": "smoothup",
    "whip_down": "smoothdown",
}

TRANSITIONS = {
    "fade",
    "dissolve",
    "fadeblack",
    "fadewhite",
    "wipeleft",
    "wiperight",
    "wipeup",
    "wipedown",
    "slideleft",
    "slideright",
    "slideup",
    "slidedown",
    "smoothleft",
    "smoothright",
    "smoothup",
    "smoothdown",
    "zoomin",
    "circleopen",
    "circleclose",
}


def resolve_transition(name: str | None) -> str:
    key = (name or "fade").strip().lower()
    key = TRANSITION_ALIASES.get(key, key)
    if key not in TRANSITIONS:
        valid = sorted(TRANSITIONS | set(TRANSITION_ALIASES))
        raise ValueError(f"transition_type must be one of {valid}.")
    return key


@dataclass
class Segment:
    kind: str  # "video" | "image"
    path: Path
    duration: float
    trim_start: float = 0.0
    motion: str = "zoom_in"
    transition: float = 0.0  # transition duration into the next segment
    transition_type: str = "fade"  # xfade transition style (fade, wipeleft, smoothright, whip_left, ...)
    keep_audio: bool = True  # use the clip's native audio (SFX/ambience)
    audio_gain_db: float = 0.0
    has_audio: bool = False
    speed: float = 1.0  # playback speed multiplier for video segments (0.5..2.0)
    speed_ramp: str = "none"  # "none" | "ramp_in" | "ramp_out" | "ease"
    audio_lead_in: float = 0.0  # J-cut: incoming audio starts this many seconds before the visual cut
    audio_tail_out: float = 0.0  # L-cut: outgoing audio lingers this many seconds past the visual cut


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
    j_cut_seconds: float = 0.0  # timeline-wide default J-cut overlap for incoming clip audio
    transition_sfx: bool = False  # add subtle synthesized whooshes across cuts
    transition_sfx_gain_db: float = -18.0


def segment_starts(segments: list[Segment]) -> tuple[list[float], float]:
    """Start time of each segment on the output timeline and the total duration (transitions overlap)."""
    starts, cursor = [], 0.0
    for i, seg in enumerate(segments):
        starts.append(round(cursor, 3))
        overlap = seg.transition if i < len(segments) - 1 else 0.0
        cursor += seg.duration - overlap
    total = starts[-1] + segments[-1].duration if segments else 0.0
    return starts, round(total, 3)


def dynamic_durations(count: int, total_seconds: float, overlap: float = 0.35) -> list[float]:
    """Compute varied cinematic shot durations instead of uniform flat cuts.

    Opening establishing beat is longer (~1.3x), middle beats alternate punchy energy cuts (~0.75-0.95x),
    and the closing hero/CTA beat holds longer (~1.25x), scaled to hit `total_seconds` exactly.
    """
    if count <= 0:
        return []
    if count == 1:
        return [round(max(total_seconds, 1.0), 2)]
    if count == 2:
        weights = [1.1, 1.0]
    elif count == 3:
        weights = [1.15, 0.85, 1.1]
    else:
        weights = [1.3]
        middle_pattern = (0.78, 0.92, 0.72, 1.05)
        for i in range(count - 2):
            weights.append(middle_pattern[i % len(middle_pattern)])
        weights.append(1.25)

    effective_total = max(total_seconds, count * 0.9)
    sum_durations = effective_total + overlap * (count - 1)
    total_w = sum(weights)
    raw = [max(0.8, round(sum_durations * (w / total_w), 2)) for w in weights]
    # Absorb rounding residual on the final beat so total matches closely
    residual = round(sum_durations - sum(raw), 2)
    raw[-1] = max(0.8, round(raw[-1] + residual, 2))
    return raw


def snap_segments_to_beats(
    durations: list[float],
    transitions: list[float],
    beats: list[float],
    min_duration: float = 0.75,
) -> list[float]:
    """Snap interior cut points to the nearest detected musical beat while preserving transitions."""
    if len(durations) <= 1 or not beats:
        return list(durations)

    # Current cut start times
    starts = [0.0]
    cursor = 0.0
    for i in range(len(durations) - 1):
        cursor += durations[i] - (transitions[i] if i < len(transitions) else 0.0)
        starts.append(cursor)
    total = starts[-1] + durations[-1]

    snapped_starts = [0.0]
    for i in range(1, len(starts)):
        target = starts[i]
        prev_start = snapped_starts[-1]
        tr = transitions[i - 1] if i - 1 < len(transitions) else 0.0
        min_allowed = prev_start + max(min_duration - tr, 0.4)
        max_allowed = total - (len(starts) - i) * 0.6
        nearest = min(beats, key=lambda b: abs(b - target))
        chosen = nearest if min_allowed <= nearest <= max_allowed else target
        snapped_starts.append(round(chosen, 3))

    out: list[float] = []
    for i in range(len(durations)):
        tr = transitions[i] if i < len(transitions) - 1 else 0.0
        if i < len(durations) - 1:
            dur = (snapped_starts[i + 1] - snapped_starts[i]) + tr
        else:
            dur = total - snapped_starts[i]
        out.append(round(max(dur, min_duration), 3))
    return out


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


def _speed_pts_filter(speed: float, ramp: str, duration: float) -> str:
    """Return a monotonic setpts filter for constant speed or subtle cinematic speed ramps."""
    if ramp not in SPEED_RAMPS:
        raise ValueError(f"speed_ramp must be one of {sorted(SPEED_RAMPS)}.")
    base = f"(PTS-STARTPTS)/{speed:.4f}" if abs(speed - 1.0) > 1e-3 else "(PTS-STARTPTS)"
    if ramp == "none":
        return f"setpts={base}"
    # Piecewise-linear monotonic timestamp mapping in seconds (using T-T0 via (PTS-STARTPTS)*TB).
    # Ramp-in enters slightly briskly (~1.18x over first 0.55s) then settles to 1.0x.
    # Ramp-out accelerates gently (~1.25x over the final 0.5s) into the outgoing cut.
    t = f"({base}*TB)"
    if ramp == "ramp_in":
        edge = min(0.55, duration * 0.35)
        expr = f"(if(lte({t},{edge:.3f}),{t}*0.85,{edge * 0.85:.4f}+({t}-{edge:.3f})))/TB"
    elif ramp == "ramp_out":
        edge = max(0.3, duration - 0.5)
        expr = f"(if(lte({t},{edge:.3f}),{t},{edge:.3f}+({t}-{edge:.3f})*0.80))/TB"
    else:  # ease
        in_e = min(0.45, duration * 0.25)
        out_e = max(in_e + 0.2, duration - 0.45)
        in_out = in_e * 0.86
        mid_out = in_out + (out_e - in_e)
        expr = (
            f"(if(lte({t},{in_e:.3f}),{t}*0.86,"
            f"if(lte({t},{out_e:.3f}),{in_out:.4f}+({t}-{in_e:.3f}),"
            f"{mid_out:.4f}+({t}-{out_e:.3f})*0.82)))/TB"
        )
    return f"setpts='{expr}'"


def build_command(spec: RenderSpec, out_path: Path) -> tuple[list[str], float]:
    """Return (ffmpeg args without the binary, total duration)."""
    if not spec.segments:
        raise ValueError("The timeline needs at least one segment.")
    for seg in spec.segments:
        if seg.duration <= 0:
            raise ValueError("Segment durations must be positive.")
        if seg.motion not in MOTIONS:
            raise ValueError(f"motion must be one of {sorted(MOTIONS)}.")
        if not (0.5 <= seg.speed <= 2.0):
            raise ValueError("Segment speed must be between 0.5 and 2.0.")
        if seg.speed_ramp not in SPEED_RAMPS:
            raise ValueError(f"speed_ramp must be one of {sorted(SPEED_RAMPS)}.")
        resolve_transition(seg.transition_type)
    w, h, fps = spec.width, spec.height, spec.fps
    starts, total = segment_starts(spec.segments)
    args: list[str] = ["-y"]
    filters: list[str] = []
    idx = 0

    # Video segments. Per-input "-threads" caps decoder frame-threading (containers often report many host CPUs).
    # Clips are opened video-only here; their audio comes from separate audio-only inputs below. Sharing one
    # demuxer would let the audio mix (which needs every clip's audio from t=0) pull video frames long before
    # the crossfade consumes them, buffering hundreds of MB of 1080p frames.
    # Every segment normalizes to strict CFR (`fps=fps=<fps>:round=near`) and a shared timebase (`settb=AVTB`)
    # before concatenation/xfade to eliminate micro-stutter across mixed-FPS clips.
    dec = ["-threads", str(spec.threads)]
    for i, seg in enumerate(spec.segments):
        if seg.kind == "video":
            src_pull = seg.duration * max(seg.speed, 1.0) + (0.8 if seg.speed_ramp != "none" else 0.5)
            args += dec + ["-an", "-ss", f"{seg.trim_start:.3f}", "-t", f"{src_pull:.3f}", "-i", str(seg.path)]
            pts_step = _speed_pts_filter(seg.speed, seg.speed_ramp, seg.duration)
            chain = (
                f"[{idx}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,"
                f"{pts_step},fps=fps={fps}:round=near,settb=AVTB,"
                f"tpad=stop_mode=clone:stop_duration={seg.duration:.3f},trim=duration={seg.duration:.3f},"
                f"setpts=PTS-STARTPTS,format=yuv420p[v{i}]"
            )
        elif seg.kind == "image":
            args += dec + ["-i", str(seg.path)]
            frames = round(seg.duration * fps)
            chain = (
                f"[{idx}:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
                f"{_zoompan(seg.motion, frames, w, h, fps)},fps=fps={fps}:round=near,settb=AVTB,setsar=1,"
                f"trim=duration={seg.duration:.3f},setpts=PTS-STARTPTS,format=yuv420p[v{i}]"
            )
        else:
            raise ValueError("Segment kind must be 'video' or 'image'.")
        filters.append(chain)
        idx += 1

    current = "v0"
    for i in range(1, len(spec.segments)):
        prev_seg = spec.segments[i - 1]
        t = prev_seg.transition
        out = f"x{i}"
        if t > 0:
            tr_name = resolve_transition(prev_seg.transition_type)
            filters.append(f"[{current}][v{i}]xfade=transition={tr_name}:duration={t:.3f}:offset={starts[i]:.3f}[{out}]")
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

    # Audio: native clip audio (SFX/ambience bed) with J-cut / L-cut overlaps.
    def _audio_chain(
        src: str,
        duration: float | None,
        gain: float,
        start: float,
        fade_in: float,
        fade_out: float,
        label: str,
        speed: float = 1.0,
    ) -> str:
        parts = [f"[{src}]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"]
        if abs(speed - 1.0) > 1e-3:
            parts.append(f"atempo={speed:.4f}")
        if duration is not None:
            parts.append(f"apad,atrim=0:{duration:.3f},asetpts=PTS-STARTPTS")
        if fade_in > 0:
            parts.append(f"afade=t=in:st=0:d={fade_in:.3f}")
        if fade_out > 0 and duration is not None:
            parts.append(f"afade=t=out:st={max(duration - fade_out, 0):.3f}:d={fade_out:.3f}")
        if gain:
            parts.append(f"volume={gain:.2f}dB")
        delay = int(round(max(start, 0.0) * 1000))
        if delay:
            parts.append(f"adelay={delay}|{delay}")
        parts.append("apad")
        return ",".join(parts) + f"[{label}]"

    bed_labels, plain_labels = [], []
    for i, seg in enumerate(spec.segments):
        if seg.kind == "video" and seg.keep_audio and seg.has_audio:
            j_lead = seg.audio_lead_in if seg.audio_lead_in > 0 else (spec.j_cut_seconds if i > 0 else 0.0)
            j_lead = min(max(0.0, j_lead), starts[i]) if i > 0 else 0.0
            l_tail = max(0.0, seg.audio_tail_out) if i < len(spec.segments) - 1 else 0.0

            audio_start = round(starts[i] - j_lead, 3)
            if j_lead > 0 and seg.trim_start >= j_lead:
                audio_trim_start = round(seg.trim_start - j_lead, 3)
                audio_dur = seg.duration + j_lead + l_tail
            else:
                audio_trim_start = seg.trim_start
                audio_dur = seg.duration + l_tail
            audio_dur = min(audio_dur, max(0.1, total - audio_start))

            src_audio_pull = audio_dur * max(seg.speed, 1.0) + 0.5
            args += dec + ["-vn", "-ss", f"{audio_trim_start:.3f}", "-t", f"{src_audio_pull:.3f}", "-i", str(seg.path)]
            base_in = spec.segments[i - 1].transition if i > 0 else 0.05
            base_out = seg.transition if i < len(spec.segments) - 1 else 0.3
            fade_in = max(base_in, j_lead * 0.75, 0.03)
            fade_out = max(base_out, l_tail * 0.75, 0.03)
            filters.append(
                _audio_chain(
                    f"{idx}:a", audio_dur, spec.sfx_gain_db + seg.audio_gain_db,
                    audio_start, fade_in, fade_out, f"sfx{i}", speed=seg.speed,
                )
            )
            bed_labels.append(f"sfx{i}")
            idx += 1

    # Optional subtle synthesized transition whooshes at each visual cut boundary
    if spec.transition_sfx and len(spec.segments) > 1:
        for i in range(1, len(spec.segments)):
            cut_t = starts[i]
            whoosh_dur = max(0.28, min(0.50, (spec.segments[i - 1].transition or 0.35) + 0.12))
            whoosh_start = max(0.0, cut_t - whoosh_dur * 0.45)
            delay_ms = int(round(whoosh_start * 1000))
            half = whoosh_dur / 2
            lbl = f"wh{i}"
            filters.append(
                f"anoisesrc=d={whoosh_dur:.3f}:c=pink:r=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"bandpass=f=850:width_type=h:w=1100,"
                f"afade=t=in:st=0:d={half:.3f},afade=t=out:st={half:.3f}:d={half:.3f},"
                f"volume={spec.transition_sfx_gain_db:.2f}dB,adelay={delay_ms}|{delay_ms},apad[{lbl}]"
            )
            bed_labels.append(lbl)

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
