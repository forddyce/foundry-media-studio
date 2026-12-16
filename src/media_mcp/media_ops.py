"""ffmpeg helpers (bundled binary from imageio-ffmpeg): probe, extract audio stems, posters, speech segments."""

from __future__ import annotations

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


def version_info() -> dict:
    proc = subprocess.run([ffmpeg_exe(), "-hide_banner", "-filters"], capture_output=True, timeout=30, check=False)
    filters = proc.stdout.decode("utf-8", errors="replace")
    needed = ["zoompan", "xfade", "loudnorm", "sidechaincompress", "overlay", "amix", "adelay", "afade", "silencedetect"]
    ver = subprocess.run([ffmpeg_exe(), "-version"], capture_output=True, timeout=30, check=False).stdout.decode().splitlines()[0]
    return {"version": ver, "filters": {f: (f" {f} " in filters) for f in needed}}
