"""Image generation and editing with gpt-image models deployed in the Foundry resource."""

from __future__ import annotations

import base64
import re

from . import foundry_http, imaging
from .config import get_settings

QUALITIES = {"low", "medium", "high", "xhigh", "max", "auto"}
SIZE_RE = re.compile(r"^(\d{2,4})x(\d{2,4})$")


def resolve_deployment(model: str | None) -> str:
    settings = get_settings()
    aliases = {
        "": settings.image_final_deployment,
        "final": settings.image_final_deployment,
        "draft": settings.image_draft_deployment,
        "gpt-image-2": settings.image_final_deployment,
        "gpt-image-2.5-flare": settings.image_draft_deployment,
    }
    key = (model or "").strip().lower()
    if key not in aliases:
        raise ValueError(f"Unknown image model '{model}'. Use 'final' (gpt-image-2) or 'draft' (gpt-image-2.5-flare).")
    return aliases[key]


def parse_size(size: str) -> tuple[int, int]:
    """Validate a WxH size for gpt-image-2/2.5: multiples of 16, edges <= 3840, ratio <= 3:1, 0.65-8.3 MP."""
    match = SIZE_RE.match((size or "").strip().lower())
    if not match:
        raise ValueError("size must look like 1536x864.")
    width, height = int(match.group(1)), int(match.group(2))
    if width % 16 or height % 16:
        raise ValueError("Both edges must be multiples of 16 (e.g. 1920x1088, 1536x864, 1280x720).")
    if max(width, height) > 3840:
        raise ValueError("Neither edge may exceed 3840 px.")
    if max(width, height) / min(width, height) > 3:
        raise ValueError("Aspect ratio must be between 1:3 and 3:1.")
    pixels = width * height
    if not 655_360 <= pixels <= 8_294_400:
        raise ValueError("Total pixels must be between 655,360 and 8,294,400 (e.g. 1280x720 to 3840x2160).")
    return width, height


def _quality(quality: str) -> str:
    quality = (quality or "medium").lower()
    if quality not in QUALITIES:
        raise ValueError(f"quality must be one of {sorted(QUALITIES)}.")
    return quality


def generate(prompt: str, size: str, quality: str = "medium", n: int = 1, model: str = "final") -> list[bytes]:
    parse_size(size)
    body = {
        "model": resolve_deployment(model),
        "prompt": prompt,
        "size": size,
        "quality": _quality(quality),
        "n": max(1, min(n, 4)),
        "output_format": "png",
    }
    response = foundry_http.request("POST", f"{get_settings().openai_base}/images/generations", json=body, timeout=300)
    return [base64.b64decode(item["b64_json"]) for item in response.json().get("data", [])]


def edit(
    prompt: str,
    images: list[bytes],
    size: str,
    quality: str = "high",
    n: int = 1,
    model: str = "final",
    mask: bytes | None = None,
) -> list[bytes]:
    """Edit or compose from 1-8 reference images (the first image is the primary canvas)."""
    if not images:
        raise ValueError("At least one reference image is required for editing.")
    parse_size(size)
    field = "image[]" if len(images) > 1 else "image"
    files = [(field, (f"reference-{i}.png", imaging.to_png(img, max_edge=2048), "image/png")) for i, img in enumerate(images[:8])]
    if mask:
        files.append(("mask", ("mask.png", imaging.to_png(mask, max_edge=2048), "image/png")))
    data = {
        "model": resolve_deployment(model),
        "prompt": prompt,
        "size": size,
        "quality": _quality(quality),
        "n": str(max(1, min(n, 4))),
    }
    response = foundry_http.request("POST", f"{get_settings().openai_base}/images/edits", data=data, files=files, timeout=300)
    return [base64.b64decode(item["b64_json"]) for item in response.json().get("data", [])]
