"""Video / B-roll generation with fal models deployed in the Foundry resource (async submit + poll)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from . import foundry_http, storage
from .auth import bearer_headers
from .config import get_settings

# Verified against the deployed gateway: '/providers/falai/v1' + deployment name as `model`.
# The unversioned form is kept as a fallback because Microsoft's docs show both.
ROUTE_PREFIXES = ("/providers/falai/v1", "/providers/falai")
TERMINAL_FAILURES = {"FAILED", "CANCELED", "CANCELLED", "ERROR"}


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


def submit(model: VideoModel, route: str, payload: dict[str, Any]) -> dict[str, str]:
    """Submit a generation job. Returns request_id, prefix and the gateway's status/response URLs."""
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
            "request_id": request_id,
            "prefix": prefix,
            "status_url": body.get("status_url") or _url(prefix, model, f"requests/{request_id}/status"),
            "response_url": body.get("response_url") or _url(prefix, model, f"requests/{request_id}"),
        }
    raise last_error or foundry_http.FoundryError("Video route not found.")


def _trusted_gateway_url(url: str) -> str:
    """Only follow gateway URLs that point at this Foundry resource (the bearer token is attached)."""
    host = urlparse(url).hostname or ""
    if host != f"{get_settings().foundry_account}.services.ai.azure.com":
        raise foundry_http.FoundryError(f"Unexpected gateway host in job URL: {host}")
    return url


def status(job: dict[str, Any]) -> dict[str, Any]:
    return foundry_http.request("GET", _trusted_gateway_url(job["status_url"]), timeout=60).json()


def result(job: dict[str, Any]) -> dict[str, Any]:
    return foundry_http.request("GET", _trusted_gateway_url(job["response_url"]), timeout=60).json()


def download(video_url: str) -> bytes:
    """Download the finished video. The Entra token is only sent to this Foundry resource's own hosts."""
    host = urlparse(video_url).hostname or ""
    account = get_settings().foundry_account
    trusted = {f"{account}.services.ai.azure.com", f"{account}.cognitiveservices.azure.com", f"{account}.openai.azure.com"}
    headers = bearer_headers() if host in trusted else None
    return storage.fetch_url(video_url, headers=headers, timeout=300)
