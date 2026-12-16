"""Narration with Azure Speech text to speech (neural, HD and MAI-Voice voices), keyless via Entra ID."""

from __future__ import annotations

import re
import threading
from xml.sax.saxutils import escape

from . import foundry_http
from .auth import get_token
from .config import get_settings

OUTPUT_FORMATS = {
    "mp3": ("audio-48khz-192kbitrate-mono-mp3", "audio/mpeg"),
    "wav": ("riff-48khz-16bit-mono-pcm", "audio/wav"),
}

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


def synthesize_ssml(ssml: str, fmt: str = "mp3") -> tuple[bytes, str]:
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
