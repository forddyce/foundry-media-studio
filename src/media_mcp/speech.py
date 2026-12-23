"""Narration: Azure Speech (Foundry), free Edge-TTS, OpenAI TTS, or $0 offline mock cadence audio."""

from __future__ import annotations

import asyncio
import re
import tempfile
import threading
from pathlib import Path
from xml.sax.saxutils import escape

import requests

from . import foundry_http, media_ops
from .auth import get_token
from .config import get_settings

OUTPUT_FORMATS = {
    "mp3": ("audio-48khz-192kbitrate-mono-mp3", "audio/mpeg"),
    "wav": ("riff-48khz-16bit-mono-pcm", "audio/wav"),
}

OPENAI_VOICES = [
    {"name": v, "locale": "en-US", "gender": "Neutral", "type": "OpenAI", "styles": [], "status": "GA"}
    for v in ("alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse")
]

MOCK_VOICES = [
    {"name": "mock-narrator-neutral", "locale": "en-US", "gender": "Neutral", "type": "Mock", "styles": [], "status": "Local"},
    {"name": "mock-narrator-warm", "locale": "en-US", "gender": "Female", "type": "Mock", "styles": ["friendly"], "status": "Local"},
]

_endpoint_lock = threading.Lock()
_working_endpoint: dict[str, str] = {}


def _auth_header(endpoint_kind: str) -> dict[str, str]:
    token = get_token()
    if endpoint_kind == "regional":
        # Regional Speech endpoints accept Entra tokens in the form aad#<resourceId>#<token>.
        return {"Authorization": f"Bearer aad#{get_settings().foundry_resource_id}#{token}"}
    return {"Authorization": f"Bearer {token}"}


def _endpoints(path: str) -> list[tuple[str, str]]:
    settings = get_settings()
    candidates = [
        ("regional", f"{settings.tts_regional_base}{path}"),
        ("custom", f"{settings.cognitive_base}/tts{path}"),
    ]
    preferred = _working_endpoint.get("kind")
    if preferred:
        candidates.sort(key=lambda c: c[0] != preferred)
    return candidates


def _call(method: str, path: str, headers: dict[str, str] | None = None, **kwargs):
    """Try the regional endpoint (aad# token) and then the custom-domain endpoint; remember what works."""
    base_headers = dict(headers or {})
    last: Exception | None = None
    for kind, url in _endpoints(path):
        try:
            response = foundry_http.request(
                method, url, headers={**base_headers, **_auth_header(kind)}, auth=False, **kwargs
            )
        except foundry_http.FoundryError as exc:
            last = exc
            if exc.status in (401, 403, 404):
                continue
            raise
        with _endpoint_lock:
            _working_endpoint["kind"] = kind
        return response
    raise last or foundry_http.FoundryError("Speech endpoint unavailable.")


def fit_rate(rate_percent: int, duration: float, target_seconds: float) -> int:
    """Next prosody rate to land just under the target: speaking time scales with 1 / (1 + rate). Capped at +35%."""
    return min(35, round(((1 + rate_percent / 100) * duration / (target_seconds * 0.99) - 1) * 100))


def voice_locale(voice: str) -> str:
    match = re.match(r"^([a-z]{2,3}-[A-Z]{2})", voice or "")
    return match.group(1) if match else "en-US"


def build_ssml(text: str, voice: str, style: str | None = None, rate_percent: int = 0, pitch_percent: int = 0) -> str:
    body = escape(text.strip())
    prosody_attrs = []
    if rate_percent:
        prosody_attrs.append(f'rate="{rate_percent:+d}%"')
    if pitch_percent:
        prosody_attrs.append(f'pitch="{pitch_percent:+d}%"')
    if prosody_attrs:
        body = f"<prosody {' '.join(prosody_attrs)}>{body}</prosody>"
    if style:
        body = f'<mstts:express-as style="{escape(style)}">{body}</mstts:express-as>'
    return (
        '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
        f'xmlns:mstts="http://www.w3.org/2001/mstts" xml:lang="{voice_locale(voice)}">'
        f'<voice name="{escape(voice)}">{body}</voice></speak>'
    )


def _run_coro(coro):
    """Run an async coroutine safely from synchronous service code (even if a loop is running on another thread)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result_box: list = []
    err_box: list = []

    def _runner():
        try:
            result_box.append(asyncio.run(coro))
        except BaseException as exc:  # noqa: BLE001
            err_box.append(exc)

    thread = threading.Thread(target=_runner)
    thread.start()
    thread.join()
    if err_box:
        raise err_box[0]
    return result_box[0]


def _edge_voice(voice: str) -> str:
    if not voice or ":" in voice or voice.startswith("mock-"):
        return "en-US-AvaNeural"
    return voice


def _synthesize_edge(text: str, voice: str, rate_percent: int, fmt: str) -> tuple[bytes, str]:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("edge-tts is not installed. Run `pip install edge-tts` or set SPEECH_PROVIDER=mock.") from exc

    rate_str = f"{rate_percent:+d}%"
    resolved_voice = _edge_voice(voice)

    async def _gen() -> bytes:
        comm = edge_tts.Communicate(text.strip(), voice=resolved_voice, rate=rate_str)
        chunks = []
        async for msg in comm.stream():
            if msg["type"] == "audio":
                chunks.append(msg["data"])
        return b"".join(chunks)

    mp3_bytes = _run_coro(_gen())
    if not mp3_bytes:
        raise foundry_http.FoundryError(f"Edge-TTS returned empty audio for voice '{resolved_voice}'.")
    if fmt == "mp3":
        return mp3_bytes, "audio/mpeg"
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.mp3"
        dst = Path(tmp) / "out.wav"
        src.write_bytes(mp3_bytes)
        media_ops.run(["-y", "-i", str(src), "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)], timeout=60)
        return dst.read_bytes(), "audio/wav"


def _synthesize_openai(text: str, voice: str, rate_percent: int, fmt: str) -> tuple[bytes, str]:
    settings = get_settings()
    if not settings.openai_api_key:
        raise foundry_http.FoundryError("OPENAI_API_KEY is not configured.")
    valid_names = {v["name"] for v in OPENAI_VOICES}
    chosen_voice = voice if voice in valid_names else settings.openai_tts_voice
    speed = max(0.25, min(4.0, round(1.0 + rate_percent / 100.0, 2)))
    resp = requests.post(
        "https://api.openai.com/v1/audio/speech",
        headers={"Authorization": f"Bearer {settings.openai_api_key}", "Content-Type": "application/json"},
        json={
            "model": settings.openai_tts_model,
            "voice": chosen_voice,
            "input": text.strip(),
            "speed": speed,
            "response_format": fmt,
        },
        timeout=120,
    )
    if resp.status_code >= 400:
        raise foundry_http.FoundryError(f"OpenAI TTS returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
    return resp.content, OUTPUT_FORMATS[fmt][1]


def _synthesize_mock(text: str, rate_percent: int, fmt: str) -> tuple[bytes, str]:
    """Synthesize sentence-paced tone bursts separated by pauses so caption timing and ducking work offline ($0)."""
    clean = re.sub(r"<[^>]+>", " ", text or "").strip() or "Mock narration."
    phrases = [p.strip() for p in re.split(r"(?<=[.!?])\s+", clean) if p.strip()] or [clean]
    speed = max(0.5, 1.0 + rate_percent / 100.0)

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / f"mock.{fmt}"
        inputs: list[str] = []
        concat_labels: list[str] = []
        idx = 0
        for p_i, phrase in enumerate(phrases):
            words = max(1, len(phrase.split()))
            dur = max(0.45, round((words / 2.3) / speed, 2))
            freq = 220 + (p_i % 5) * 45
            inputs += ["-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={dur:.2f}"]
            concat_labels.append(f"[{idx}:a]")
            idx += 1
            if p_i < len(phrases) - 1:
                inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=0.30"]
                concat_labels.append(f"[{idx}:a]")
                idx += 1

        filter_graph = "".join(concat_labels) + f"concat=n={len(concat_labels)}:v=0:a=1,volume=-14dB[aout]"
        codec = ["-c:a", "libmp3lame", "-b:a", "128k"] if fmt == "mp3" else ["-c:a", "pcm_s16le"]
        args = ["-y", *inputs, "-filter_complex", filter_graph, "-map", "[aout]", "-ar", "48000", "-ac", "1", *codec, str(out)]
        media_ops.run(args, timeout=60)
        return out.read_bytes(), OUTPUT_FORMATS[fmt][1]


def synthesize_text(
    text: str,
    voice: str,
    style: str | None = None,
    rate_percent: int = 0,
    fmt: str = "mp3",
) -> tuple[bytes, str]:
    provider = get_settings().speech_provider
    if provider == "mock":
        return _synthesize_mock(text, rate_percent, fmt)
    if provider == "edge":
        return _synthesize_edge(text, voice, rate_percent, fmt)
    if provider == "openai":
        return _synthesize_openai(text, voice, rate_percent, fmt)
    if provider == "foundry":
        return synthesize_ssml(build_ssml(text, voice, style, rate_percent), fmt)
    raise ValueError(f"Unsupported SPEECH_PROVIDER '{provider}'. Use foundry, edge, openai, or mock.")


def synthesize_ssml(ssml: str, fmt: str = "mp3") -> tuple[bytes, str]:
    provider = get_settings().speech_provider
    if provider == "mock":
        return _synthesize_mock(ssml, 0, fmt)
    if provider in ("edge", "openai"):
        plain = re.sub(r"<[^>]+>", " ", ssml).strip()
        return synthesize_text(plain, get_settings().default_voice, None, 0, fmt)
    output_format, content_type = OUTPUT_FORMATS[fmt]
    response = _call(
        "POST",
        "/cognitiveservices/v1",
        data=ssml.encode("utf-8"),
        headers={
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": output_format,
            "User-Agent": "foundry-media-studio-mcp",
        },
        timeout=120,
    )
    return response.content, content_type


def list_voices(locale: str | None = None, contains: str | None = None, limit: int = 60) -> list[dict]:
    provider = get_settings().speech_provider
    if provider == "mock":
        return MOCK_VOICES[:limit]
    if provider == "openai":
        return OPENAI_VOICES[:limit]
    if provider == "edge":
        try:
            import edge_tts
        except ImportError as exc:
            raise RuntimeError("edge-tts is not installed.") from exc
        raw = _run_coro(edge_tts.list_voices())
        out = []
        for v in raw:
            name = v.get("ShortName", "")
            loc = v.get("Locale", "")
            if locale and not loc.lower().startswith(locale.lower()):
                continue
            if contains and contains.lower() not in (name + " " + v.get("FriendlyName", "")).lower():
                continue
            out.append(
                {
                    "name": name,
                    "locale": loc,
                    "gender": v.get("Gender"),
                    "type": "EdgeNeural (Free)",
                    "styles": (v.get("VoiceTag") or {}).get("VoicePersonalities", [])[:8],
                    "status": "Free",
                }
            )
        return out[:limit]

    voices = _call("GET", "/cognitiveservices/voices/list", timeout=60).json()
    out = []
    for v in voices:
        name = v.get("ShortName", "")
        if locale and not v.get("Locale", "").lower().startswith(locale.lower()):
            continue
        if contains and contains.lower() not in (name + " " + v.get("VoiceType", "")).lower():
            continue
        out.append(
            {
                "name": name,
                "locale": v.get("Locale"),
                "gender": v.get("Gender"),
                "type": v.get("VoiceType"),
                "styles": v.get("StyleList", [])[:12],
                "status": v.get("Status"),
            }
        )
    return out[:limit]
