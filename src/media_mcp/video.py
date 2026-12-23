"""Video / B-roll generation: Microsoft Foundry fal gateway, direct fal.ai API, or $0 mock mode."""

from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from . import foundry_http, media_ops, storage
from .auth import bearer_headers
from .config import get_settings

# Verified against the deployed gateway: '/providers/falai/v1' + deployment name as `model`.
# The unversioned form is kept as a fallback because Microsoft's docs show both.
ROUTE_PREFIXES = ("/providers/falai/v1", "/providers/falai")
TERMINAL_FAILURES = {"FAILED", "CANCELED", "CANCELLED", "ERROR"}

# Direct fal.ai queue endpoints (used when VIDEO_PROVIDER=fal with FAL_KEY).
# Any entry can be overridden via env var FAL_VIDEO_ENDPOINT_<KEY>_<MODE>, e.g. FAL_VIDEO_ENDPOINT_KLING_V3_PRO_IMAGE.
FAL_DIRECT_ENDPOINTS: dict[tuple[str, str], str] = {
    ("ltx-fast", "text"): "fal-ai/ltx-2.3/text-to-video/fast",
    ("ltx-fast", "image"): "fal-ai/ltx-2.3/image-to-video/fast",
    ("ltx-pro", "text"): "fal-ai/ltx-2.3/text-to-video",
    ("ltx-pro", "image"): "fal-ai/ltx-2.3/image-to-video",
    ("kling-v3-pro", "text"): "fal-ai/kling-video/v3/pro/text-to-video",
    ("kling-v3-pro", "image"): "fal-ai/kling-video/v3/pro/image-to-video",
    ("minimax-h3-max", "text"): "fal-ai/minimax/hailuo-02/pro/text-to-video",
    ("minimax-h3-max", "image"): "fal-ai/minimax/hailuo-02/pro/image-to-video",
    ("minimax-h3-max", "reference"): "fal-ai/minimax/hailuo-02/pro/image-to-video",
}


@dataclass(frozen=True)
class VideoModel:
    key: str
    root: str
    text_route: str
    image_route: str
    durations: tuple
    resolutions: tuple
    aspect_ratios: tuple
    native_audio: bool
    image_field: str
    duration_as_string: bool = False
    reference_route: str | None = None
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


MODELS: dict[str, VideoModel] = {
    "ltx-fast": VideoModel(
        key="ltx-fast",
        root="lightricks/ltx-2.5",
        text_route="text-to-video/fast",
        image_route="image-to-video/fast",
        durations=(6, 8, 10, 12, 14, 16, 18, 20),
        resolutions=("720p", "1080p", "1440p", "2160p"),
        aspect_ratios=("16:9", "9:16"),
        native_audio=True,
        image_field="image_url",
        notes="Cheapest/fastest; use for motion tests and previz. Synchronized audio.",
    ),
    "ltx-pro": VideoModel(
        key="ltx-pro",
        root="lightricks/ltx-2.5",
        text_route="text-to-video/pro",
        image_route="image-to-video/pro",
        durations=(6, 8, 10),
        resolutions=("720p", "1080p"),
        aspect_ratios=("16:9", "9:16"),
        native_audio=True,
        image_field="image_url",
        notes="High-fidelity finals up to 10 s. Synchronized audio.",
    ),
    "kling-v3-pro": VideoModel(
        key="kling-v3-pro",
        root="kling/v3/pro",
        text_route="text-to-video",
        image_route="image-to-video",
        durations=tuple(range(3, 16)),
        resolutions=(),
        aspect_ratios=("16:9", "9:16", "1:1"),
        native_audio=True,
        image_field="start_image_url",
        duration_as_string=True,
        notes="Cinematic, multi-shot capable; native audio (SFX/ambience). US Data Zone.",
    ),
    "minimax-h3-max": VideoModel(
        key="minimax-h3-max",
        root="minimax/h3-max",
        text_route="text-to-video",
        image_route="image-to-video",
        durations=tuple(range(1, 16)),
        resolutions=("480P", "768P", "1080P"),
        aspect_ratios=("21:9", "16:9", "4:3", "1:1", "3:4", "9:16"),
        native_audio=False,
        image_field="image_url",
        reference_route="reference-to-video",
        notes="Reference-guided variations (images/video/audio references). Audio only via target_audio_url.",
    ),
}


def describe_models() -> list[dict[str, Any]]:
    return [
        {
            "model": m.key,
            "durations_s": list(m.durations),
            "resolutions": list(m.resolutions),
            "aspect_ratios": list(m.aspect_ratios),
            "native_audio": m.native_audio,
            "modes": ["text", "image"] + (["reference"] if m.reference_route else []),
            "notes": m.notes,
        }
        for m in MODELS.values()
    ]


def get_model(key: str) -> VideoModel:
    model = MODELS.get((key or "").strip().lower())
    if not model:
        raise ValueError(f"Unknown video model '{key}'. Choose one of: {', '.join(MODELS)}.")
    return model


def build_payload(
    model: VideoModel,
    deployment: str,
    prompt: str,
    duration: int,
    mode: str,
    resolution: str | None = None,
    aspect_ratio: str | None = None,
    generate_audio: bool = True,
    image_url: str | None = None,
    end_image_url: str | None = None,
    negative_prompt: str | None = None,
    camera_motion: str | None = None,
    references: list[dict[str, str]] | None = None,
    target_audio_url: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Return (route, payload) for a model; validates options against the model's schema."""
    if duration not in model.durations:
        raise ValueError(f"{model.key} supports durations {list(model.durations)} seconds.")
    if aspect_ratio and model.aspect_ratios and aspect_ratio not in model.aspect_ratios:
        raise ValueError(f"{model.key} supports aspect ratios {list(model.aspect_ratios)}.")
    if resolution and model.resolutions and resolution not in model.resolutions:
        raise ValueError(f"{model.key} supports resolutions {list(model.resolutions)}.")

    payload: dict[str, Any] = {"model": deployment, "prompt": prompt}
    payload["duration"] = str(duration) if model.duration_as_string else duration

    if mode == "text":
        route = model.text_route
    elif mode == "image":
        if not image_url:
            raise ValueError("mode 'image' requires image (an image asset id or https URL).")
        route = model.image_route
        payload[model.image_field] = image_url
        if end_image_url:
            payload["end_image_url"] = end_image_url
    elif mode == "reference":
        if not model.reference_route:
            raise ValueError(f"{model.key} does not support reference-to-video; use minimax-h3-max.")
        if not references:
            raise ValueError("mode 'reference' requires references.")
        route = model.reference_route
        payload["references"] = references
    else:
        raise ValueError("mode must be 'text', 'image' or 'reference'.")

    if model.key.startswith("ltx"):
        payload["resolution"] = resolution or "1080p"
        payload["aspect_ratio"] = aspect_ratio or ("auto" if mode == "image" and model.key == "ltx-pro" else "16:9")
        payload["fps"] = 25
        payload["generate_audio"] = bool(generate_audio)
        if camera_motion:
            payload["camera_motion"] = camera_motion
    elif model.key == "kling-v3-pro":
        payload["generate_audio"] = bool(generate_audio)
        if mode == "text":
            payload["aspect_ratio"] = aspect_ratio or "16:9"
        payload["negative_prompt"] = negative_prompt or "blur, distort, low quality, text, watermark, logo"
    elif model.key == "minimax-h3-max":
        payload["resolution"] = resolution or "1080P"
        payload["prompt_expansion_mode"] = "disabled"
        if mode == "text":
            payload["aspect_ratio"] = aspect_ratio or "16:9"
        if target_audio_url:
            payload["target_audio_url"] = target_audio_url
    return route, payload


def _url(prefix: str, model: VideoModel, tail: str) -> str:
    return f"{get_settings().services_base}{prefix}/{model.root}/{tail}"


def _fal_direct_endpoint(model: VideoModel, route: str) -> str:
    mode = "reference" if "reference" in route else ("image" if "image" in route else "text")
    env_key = f"FAL_VIDEO_ENDPOINT_{model.key.upper().replace('-', '_')}_{mode.upper()}"
    return os.environ.get(env_key) or FAL_DIRECT_ENDPOINTS[(model.key, mode)]


def _fal_headers() -> dict[str, str]:
    key = get_settings().fal_key
    if not key:
        raise foundry_http.FoundryError("FAL_KEY is not configured.")
    return {"Authorization": f"Key {key}", "Content-Type": "application/json"}


def submit(model: VideoModel, route: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Submit a generation job. Returns request_id, provider, and status/response URLs."""
    provider = get_settings().video_provider
    if provider == "mock":
        req_id = f"mock-{uuid.uuid4().hex[:10]}"
        duration = int(payload.get("duration", 4))
        ar = payload.get("aspect_ratio") or "16:9"
        w, h = {"9:16": (720, 1280), "1:1": (720, 720)}.get(ar, (1280, 720))
        audio = 1 if payload.get("generate_audio", True) and model.native_audio else 0
        seed = hashlib.sha256(str(payload.get("prompt", "")).encode()).hexdigest()[:8]
        qs = urlencode({"duration": duration, "w": w, "h": h, "audio": audio, "seed": seed})
        return {
            "provider": "mock",
            "request_id": req_id,
            "prefix": "mock",
            "status_url": f"mock://status/{req_id}",
            "response_url": f"mock://result/{req_id}?{qs}",
        }

    if provider == "fal":
        endpoint = _fal_direct_endpoint(model, route)
        fal_payload = {k: v for k, v in payload.items() if k != "model"}
        resp = requests.post(
            f"https://queue.fal.run/{endpoint}",
            headers=_fal_headers(),
            json=fal_payload,
            timeout=120,
        )
        if resp.status_code >= 400:
            raise foundry_http.FoundryError(f"fal.ai queue ({endpoint}) returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
        body = resp.json()
        request_id = body.get("request_id")
        if not request_id:
            raise foundry_http.FoundryError(f"No request_id in fal.ai response: {resp.text[:300]}")
        return {
            "provider": "fal",
            "request_id": request_id,
            "prefix": endpoint,
            "status_url": body.get("status_url") or f"https://queue.fal.run/{endpoint}/requests/{request_id}/status",
            "response_url": body.get("response_url") or f"https://queue.fal.run/{endpoint}/requests/{request_id}",
        }

    if provider != "foundry":
        raise ValueError(f"Unsupported VIDEO_PROVIDER '{provider}'. Use foundry, fal, or mock.")

    last_error: Exception | None = None
    for prefix in ROUTE_PREFIXES:
        try:
            response = foundry_http.request("POST", _url(prefix, model, route), json=payload, timeout=120, attempts=3)
        except foundry_http.FoundryError as exc:
            # A wrong route form surfaces as 404 or 400 "Unknown model"; try the next form.
            if exc.status == 404 or (exc.status == 400 and "unknown model" in str(exc).lower()):
                last_error = exc
                continue
            raise
        body = response.json()
        request_id = body.get("request_id")
        if not request_id:
            raise foundry_http.FoundryError(f"No request_id in response: {response.text[:300]}")
        return {
            "provider": "foundry",
            "request_id": request_id,
            "prefix": prefix,
            "status_url": body.get("status_url") or _url(prefix, model, f"requests/{request_id}/status"),
            "response_url": body.get("response_url") or _url(prefix, model, f"requests/{request_id}"),
        }
    raise last_error or foundry_http.FoundryError("Video route not found.")


def _trusted_gateway_url(url: str, provider: str = "foundry") -> str:
    """Only follow gateway URLs that point at the expected provider host."""
    host = urlparse(url).hostname or ""
    if provider == "fal":
        if host != "queue.fal.run" and not host.endswith(".fal.run"):
            raise foundry_http.FoundryError(f"Unexpected fal.ai host in job URL: {host}")
        return url
    if host != f"{get_settings().foundry_account}.services.ai.azure.com":
        raise foundry_http.FoundryError(f"Unexpected gateway host in job URL: {host}")
    return url


def _fal_get_json(url: str, label: str, timeout: int = 60, retries: int = 3) -> dict[str, Any]:
    import time as _time

    last_exc: Exception | None = None
    for attempt in range(max(1, retries)):
        try:
            resp = requests.get(_trusted_gateway_url(url, "fal"), headers=_fal_headers(), timeout=(min(25, timeout), timeout))
            if resp.status_code >= 400:
                raise foundry_http.FoundryError(f"fal.ai {label} returned {resp.status_code}: {resp.text[:400]}", resp.status_code)
            return resp.json()
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt < retries - 1:
                _time.sleep(2.0 * (attempt + 1))
                continue
            raise
    assert last_exc is not None
    raise last_exc


def status(job: dict[str, Any]) -> dict[str, Any]:
    provider = job.get("provider") or ("mock" if str(job.get("status_url", "")).startswith("mock://") else "foundry")
    if provider == "mock":
        return {"status": "COMPLETED"}
    if provider == "fal":
        return _fal_get_json(job["status_url"], "status", timeout=60)
    return foundry_http.request("GET", _trusted_gateway_url(job["status_url"], "foundry"), timeout=60).json()


def result(job: dict[str, Any]) -> dict[str, Any]:
    provider = job.get("provider") or ("mock" if str(job.get("response_url", "")).startswith("mock://") else "foundry")
    if provider == "mock":
        return {"video": {"url": job["response_url"]}}
    if provider == "fal":
        return _fal_get_json(job["response_url"], "result", timeout=60)
    return foundry_http.request("GET", _trusted_gateway_url(job["response_url"], "foundry"), timeout=60).json()


def _render_mock_clip(mock_url: str) -> bytes:
    parsed = urlparse(mock_url)
    params = parse_qs(parsed.query)
    duration = max(1.0, min(float(params.get("duration", ["4"])[0]), 20.0))
    w = int(params.get("w", ["1280"])[0])
    h = int(params.get("h", ["720"])[0])
    has_audio = params.get("audio", ["1"])[0] == "1"
    seed = params.get("seed", ["0"])[0]
    freq = 280 + (int(seed[:4], 16) % 360 if seed else 0)

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "mock.mp4"
        args = [
            "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=25:duration={duration:.2f}",
        ]
        if has_audio:
            args += [
                "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration:.2f}",
                "-af", "volume=-18dB",
                "-c:a", "aac", "-b:a", "128k",
            ]
        args += [
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
            "-t", f"{duration:.2f}", "-movflags", "+faststart", str(out),
        ]
        media_ops.run(args, timeout=120)
        return out.read_bytes()


def download(video_url: str) -> bytes:
    """Download the finished video. The Entra token is only sent to this Foundry resource's own hosts."""
    if video_url.startswith("mock://"):
        return _render_mock_clip(video_url)
    host = urlparse(video_url).hostname or ""
    account = get_settings().foundry_account
    trusted = {f"{account}.services.ai.azure.com", f"{account}.cognitiveservices.azure.com", f"{account}.openai.azure.com"} if account else set()
    headers = bearer_headers() if host in trusted else None
    return storage.fetch_url(video_url, headers=headers, timeout=300)
