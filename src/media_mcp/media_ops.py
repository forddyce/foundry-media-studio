"""ffmpeg helpers (bundled binary from imageio-ffmpeg): probe, audio stems, posters, speech, motion & beat analysis."""

from __future__ import annotations

import array
import math
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path


class MediaError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    override = os.environ.get("FFMPEG_PATH")
    if override:
        return override
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def run(args: list[str], timeout: int = 240) -> str:
    """Run ffmpeg; return stderr (ffmpeg logs there). Raise MediaError with the log tail on failure."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"ffmpeg timed out after {timeout}s") from exc
    stderr = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise MediaError(f"ffmpeg failed ({proc.returncode}): {stderr[-1500:]}")
    return stderr


def probe(path: str | Path) -> dict:
    """Return duration (s), has_audio, width, height, fps parsed from ffmpeg's stream info."""
    proc = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(path)], capture_output=True, timeout=60, check=False)
    info = proc.stderr.decode("utf-8", errors="replace")
    result: dict = {"duration": 0.0, "has_audio": False, "has_video": False, "width": 0, "height": 0, "fps": 0.0}
    match = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if match:
        h, m, s = match.groups()
        result["duration"] = int(h) * 3600 + int(m) * 60 + float(s)
    video = re.search(r"Stream #.*?Video:.*?(\d{2,5})x(\d{2,5})", info)
    if video:
        result.update(has_video=True, width=int(video.group(1)), height=int(video.group(2)))
    fps = re.search(r"(\d+(?:\.\d+)?) fps", info)
    if fps:
        result["fps"] = float(fps.group(1))
    result["has_audio"] = bool(re.search(r"Stream #.*?Audio:", info))
    return result


def extract_audio(video_path: str | Path, out_path: str | Path) -> bool:
    """Extract the clip's native audio (SFX/ambience) as 48 kHz stereo WAV. Returns False if there is none."""
    if not probe(video_path)["has_audio"]:
        return False
    run(["-y", "-i", str(video_path), "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(out_path)])
    return True


def poster(video_path: str | Path, out_path: str | Path, at: float | None = None) -> None:
    duration = probe(video_path)["duration"] or 1.0
    t = at if at is not None else min(duration * 0.5, max(duration - 0.1, 0))
    run(["-y", "-ss", f"{t:.3f}", "-i", str(video_path), "-frames:v", "1", "-q:v", "2", str(out_path)])


def speech_segments(audio_path: str | Path, noise_db: int = -35, min_silence: float = 0.18) -> list[tuple[float, float]]:
    """Non-silent spans in a narration file, used to time captions to the spoken sentences."""
    duration = probe(audio_path)["duration"]
    log = run(["-i", str(audio_path), "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?\d+(?:\.\d+)?)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: (\d+(?:\.\d+)?)", log)]
    segments, cursor = [], 0.0
    for i, s in enumerate(starts):
        if s - cursor > 0.05:
            segments.append((round(max(cursor, 0.0), 3), round(s, 3)))
        cursor = ends[i] if i < len(ends) else duration
    if duration - cursor > 0.05:
        segments.append((round(cursor, 3), round(duration, 3)))
    return segments


def detect_static_lead_in(
    video_path: str | Path,
    max_trim: float = 0.8,
    threshold: float = 0.008,
    sample_fps: int = 10,
) -> float:
    """Detect frozen/static I2V ramp-up frames at the start of a clip and return trim_start seconds.

    Extracts small grayscale frames (80x45) at `sample_fps` and computes normalized mean absolute
    frame-to-frame pixel difference. Returns 0.0 if motion starts immediately OR if the entire
    sampled window is static (so intentional still/tripod shots are never trimmed blindly).
    """
    info = probe(video_path)
    duration = float(info.get("duration") or 0.0)
    if duration <= 0.8 or not info.get("has_video"):
        return 0.0
    effective_max = min(max(0.0, float(max_trim)), max(0.0, duration - 0.6))
    if effective_max <= 0.05:
        return 0.0

    w, h = 80, 45
    frame_bytes = w * h
    window = min(duration, effective_max + 0.5)
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-v", "error",
        "-t", f"{window:.3f}", "-i", str(video_path),
        "-vf", f"fps={sample_fps},scale={w}:{h},format=gray",
        "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    if proc.returncode != 0 or len(proc.stdout) < frame_bytes * 2:
        return 0.0

    raw = proc.stdout
    count = len(raw) // frame_bytes
    frames = [raw[i * frame_bytes:(i + 1) * frame_bytes] for i in range(count)]

    diffs: list[float] = []
    for prev, curr in zip(frames, frames[1:]):
        mad = sum(abs(a - b) for a, b in zip(prev, curr)) / (frame_bytes * 255.0)
        diffs.append(mad)

    # Find the first frame transition where motion clearly begins
    first_motion = next((i for i, d in enumerate(diffs) if d >= threshold), None)
    if first_motion is None or first_motion == 0:
        return 0.0
    return round(min(first_motion / sample_fps, effective_max), 3)


def detect_beats(
    audio_path: str | Path,
    min_bpm: int = 70,
    max_bpm: int = 170,
    trim_start: float = 0.0,
    max_duration: float = 180.0,
) -> dict:
    """Lightweight FFmpeg-based beat/onset detector (no external ML dependencies).

    Decodes mono 22050 Hz PCM, builds a short-time RMS energy onset flux envelope, estimates
    dominant BPM via autocorrelation, and aligns a beat grid to the strongest phase offset.
    """
    sample_rate = 22050
    hop = 512
    hop_sec = hop / sample_rate

    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-v", "error"]
    if trim_start > 0:
        cmd += ["-ss", f"{trim_start:.3f}"]
    cmd += [
        "-t", f"{max_duration:.3f}", "-i", str(audio_path),
        "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    if proc.returncode != 0 or len(proc.stdout) < hop * 4:
        return {"bpm": 120.0, "beat_interval_s": 0.5, "bar_interval_s": 2.0, "beats": [], "onsets": [], "duration": 0.0}

    samples = array.array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) - (len(proc.stdout) % 2)])
    total_samples = len(samples)
    duration = total_samples / sample_rate

    # Short-time RMS energy envelope
    n_frames = total_samples // hop
    if n_frames < 8:
        return {"bpm": 120.0, "beat_interval_s": 0.5, "bar_interval_s": 2.0, "beats": [], "onsets": [], "duration": round(duration, 3)}

    rms = []
    for i in range(n_frames):
        chunk = samples[i * hop:(i + 1) * hop]
        rms.append(math.sqrt(sum(s * s for s in chunk) / hop) / 32768.0)

    # Half-wave rectified onset flux
    flux = [0.0] + [max(0.0, rms[i] - rms[i - 1]) for i in range(1, n_frames)]
    mean_flux = sum(flux) / len(flux)
    var_flux = sum((x - mean_flux) ** 2 for x in flux) / len(flux)
    std_flux = math.sqrt(var_flux) or 1e-6

    # Local peak onsets
    peak_thresh = mean_flux + 1.25 * std_flux
    min_gap_frames = max(2, int(0.18 / hop_sec))
    onsets: list[float] = []
    last_peak = -min_gap_frames
    for i in range(1, n_frames - 1):
        if flux[i] > peak_thresh and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1] and (i - last_peak) >= min_gap_frames:
            onsets.append(round(i * hop_sec, 3))
            last_peak = i

    # Autocorrelation over candidate beat lags
    min_lag = max(2, int(round((60.0 / max_bpm) / hop_sec)))
    max_lag = min(n_frames // 2, int(round((60.0 / min_bpm) / hop_sec)))
    best_lag = max(min_lag, int(round(0.5 / hop_sec)))
    best_score = -1.0
    if max_lag > min_lag:
        for lag in range(min_lag, max_lag + 1):
            score = sum(flux[i] * flux[i - lag] for i in range(lag, n_frames)) / max(1, n_frames - lag)
            if score > best_score:
                best_score = score
                best_lag = lag

    beat_interval = best_lag * hop_sec
    bpm = 60.0 / beat_interval

    # Best phase offset for the regular beat grid
    best_phase = 0
    best_phase_score = -1.0
    for phase in range(best_lag):
        score = sum(flux[idx] for idx in range(phase, n_frames, best_lag))
        if score > best_phase_score:
            best_phase_score = score
            best_phase = phase

    beats: list[float] = []
    t = best_phase * hop_sec
    while t < duration - 0.05:
        beats.append(round(t, 3))
        t += beat_interval

    return {
        "bpm": round(bpm, 1),
        "beat_interval_s": round(beat_interval, 3),
        "bar_interval_s": round(beat_interval * 4, 3),
        "beats": beats,
        "onsets": onsets,
        "duration": round(duration, 3),
    }


def analyze_clip_qa(
    video_path: str | Path,
    sample_fps: int = 5,
    freeze_threshold: float = 0.004,
    black_luma_threshold: float = 12.0,
) -> dict:
    """Automated frame-diff + black-frame + audio QA pass for generated clips and finals.

    Returns `{passed, issues, metrics, recommended_trim_start}`.
    """
    info = probe(video_path)
    duration = float(info.get("duration") or 0.0)
    lead_in_s = detect_static_lead_in(video_path)
    issues: list[str] = []

    if not info.get("has_video") or duration <= 0.1:
        return {
            "passed": False,
            "issues": ["File has no readable video stream or zero duration."],
            "metrics": {**info, "static_lead_in_s": 0.0},
            "recommended_trim_start": 0.0,
        }

    if lead_in_s >= 0.25:
        issues.append(f"Frozen I2V lead-in detected ({lead_in_s:.2f}s); auto_trim_lead_in will trim this on compose.")

    w, h = 80, 45
    frame_bytes = w * h
    cmd = [
        ffmpeg_exe(), "-hide_banner", "-nostdin", "-v", "error",
        "-i", str(video_path),
        "-vf", f"fps={sample_fps},scale={w}:{h},format=gray",
        "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    black_frames = 0
    max_freeze_run = 0
    total_frames = 0
    if proc.returncode == 0 and len(proc.stdout) >= frame_bytes:
        raw = proc.stdout
        total_frames = len(raw) // frame_bytes
        frames = [raw[i * frame_bytes:(i + 1) * frame_bytes] for i in range(total_frames)]
        cur_freeze = 0
        for idx, frame in enumerate(frames):
            mean_luma = sum(frame) / frame_bytes
            if mean_luma < black_luma_threshold:
                black_frames += 1
            if idx > 0:
                mad = sum(abs(a - b) for a, b in zip(frames[idx - 1], frame)) / (frame_bytes * 255.0)
                if mad < freeze_threshold:
                    cur_freeze += 1
                    max_freeze_run = max(max_freeze_run, cur_freeze)
                else:
                    cur_freeze = 0

    max_freeze_s = round(max_freeze_run / sample_fps, 2)
    black_ratio = round(black_frames / max(total_frames, 1), 3)
    if max_freeze_s >= 1.0 and duration >= 2.0:
        issues.append(f"Long static/frozen stretch detected ({max_freeze_s:.2f}s).")
    if black_ratio >= 0.25:
        issues.append(f"High proportion of near-black frames ({black_ratio * 100:.0f}%).")

    mean_vol_db = None
    if info.get("has_audio"):
        v_proc = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-nostdin", "-i", str(video_path), "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, timeout=60, check=False,
        )
        v_log = v_proc.stderr.decode("utf-8", errors="replace")
        m_mean = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", v_log)
        if m_mean:
            mean_vol_db = float(m_mean.group(1))
            if mean_vol_db <= -65.0:
                issues.append(f"Audio track appears effectively silent (mean {mean_vol_db:.1f} dB).")

    blocking = [msg for msg in issues if not msg.startswith("Frozen I2V lead-in")]
    return {
        "passed": len(blocking) == 0,
        "issues": issues,
        "recommended_trim_start": lead_in_s,
        "metrics": {
            "duration": round(duration, 3),
            "width": info["width"],
            "height": info["height"],
            "fps": round(float(info.get("fps") or 0.0), 2),
            "has_audio": info["has_audio"],
            "static_lead_in_s": lead_in_s,
            "max_freeze_s": max_freeze_s,
            "black_frame_ratio": black_ratio,
            "mean_volume_db": mean_vol_db,
        },
    }


def version_info() -> dict:
    proc = subprocess.run([ffmpeg_exe(), "-hide_banner", "-filters"], capture_output=True, timeout=30, check=False)
    filters = proc.stdout.decode("utf-8", errors="replace")
    needed = ["zoompan", "xfade", "loudnorm", "sidechaincompress", "overlay", "amix", "adelay", "afade", "silencedetect", "anoisesrc", "atempo"]
    ver = subprocess.run([ffmpeg_exe(), "-version"], capture_output=True, timeout=30, check=False).stdout.decode().splitlines()[0]
    return {"version": ver, "filters": {f: (f" {f} " in filters) for f in needed}}
