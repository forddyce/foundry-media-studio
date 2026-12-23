"""Image generation and editing: Microsoft Foundry, direct APIs (fal.ai, OpenAI, Gemini), or $0 mock mode."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
import textwrap
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont

from . import foundry_http, imaging, storage
from .config import get_settings

QUALITIES = {"low", "medium", "high", "xhigh", "max", "auto"}
SIZE_RE = re.compile(r"^(\d{2,4})x(\d{2,4})$")
FONTS_DIR = Path(__file__).parent / "fonts"


def resolve_deployment(model: str | None) -> str:
    settings = get_settings()
    key = (model or "").strip().lower()
    if settings.image_provider == "fal":
        if key in ("draft", "gpt-image-2.5-flare"):
            return settings.fal_image_draft_model
        return settings.fal_image_final_model
    if settings.image_provider == "openai":
        if key in ("draft", "gpt-image-2.5-flare"):
            return settings.openai_image_draft_model
        return settings.openai_image_final_model
    if settings.image_provider == "gemini":
        if key in ("draft", "gpt-image-2.5-flare"):
            return settings.gemini_image_draft_model
        return settings.gemini_image_final_model
    if settings.image_provider == "mock":
        return f"mock-image-{'draft' if key in ('draft', 'gpt-image-2.5-flare') else 'final'}"
    aliases = {
        "": settings.image_final_deployment,
        "final": settings.image_final_deployment,
        "draft": settings.image_draft_deployment,
        "gpt-image-2": settings.image_final_deployment,
        "gpt-image-2.5-flare": settings.image_draft_deployment,
    }
    if key not in aliases:
        raise ValueError(f"Unknown image model '{model}'. Use 'final' (gpt-image-2) or 'draft' (gpt-image-2.5-flare).")
    return aliases[key]


def parse_size(size: str) -> tuple[int, int]:
    """Validate a WxH size for gpt-image-2/2.5: multiples of 16, edges <= 3840, ratio <= 3:1, 0.65-8.3 MP."""
    match = SIZE_RE.match((size or "").strip().lower())
    if not match:
        raise ValueError("size must look like 1536x864.")
    width, height = int(match.group(1)), int(match.group(2))
    if width % 2 or height % 2:
        raise ValueError("Both edges must be multiples of 16 (e.g. 1920x1088, 1536x864, 1280x720).")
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


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = FONTS_DIR / ("OpenSans-Bold.ttf" if bold else "OpenSans-Regular.ttf")
    try:
        return ImageFont.truetype(str(font_path), size=size)
    except OSError:
        return ImageFont.load_default()


def _mock_generate(prompt: str, size: str, quality: str, n: int, model: str, refs: list[bytes] | None = None) -> list[bytes]:
    width, height = parse_size(size)
    n = max(1, min(n, 4))
    outputs: list[bytes] = []
    badge = f"MOCK {'EDIT' if refs else 'IMAGE'} · {model.upper()} · {quality} · {width}x{height}"
    title_font = _load_font(max(24, width // 36), bold=True)
    body_font = _load_font(max(20, width // 42), bold=False)

    for idx in range(n):
        digest = hashlib.sha256(f"{prompt}|{idx}|{model}".encode()).digest()
        c1 = (30 + digest[0] % 110, 40 + digest[1] % 110, 65 + digest[2] % 130)
        c2 = (80 + digest[3] % 130, 50 + digest[4] % 120, 70 + digest[5] % 130)
        if refs:
            base = imaging.open_image(refs[0]).convert("RGB").resize((width, height), Image.LANCZOS)
            tint = Image.new("RGB", (width, height), c2)
            img = Image.blend(base, tint, 0.22)
        else:
            # Fast vertical gradient via 1xH strip resized to WxH
            strip = Image.new("RGB", (1, height))
            pixels = [
                (
                    int(c1[0] + (c2[0] - c1[0]) * y / max(height - 1, 1)),
                    int(c1[1] + (c2[1] - c1[1]) * y / max(height - 1, 1)),
                    int(c1[2] + (c2[2] - c1[2]) * y / max(height - 1, 1)),
                )
                for y in range(height)
            ]
            strip.putdata(pixels)
            img = strip.resize((width, height))

        draw = ImageDraw.Draw(img)
        # Decorative framing guides and accent circle so variants look visibly distinct
        cx = int(width * (0.25 + (digest[6] % 50) / 100.0))
        cy = int(height * (0.3 + (digest[7] % 40) / 100.0))
        r = min(width, height) // 6
        accent = (min(255, c2[0] + 60), min(255, c2[1] + 60), min(255, c2[2] + 60))
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=accent, width=max(4, width // 240))
        pad = max(24, width // 30)
        draw.rectangle((pad, pad, width - pad, height - pad), outline=(255, 255, 255), width=2)
        draw.text((pad * 1.5, pad * 1.4), f"{badge}  [variant {idx + 1}]", fill=(255, 255, 255), font=title_font)

        wrapped = textwrap.wrap(prompt.strip() or "(empty prompt)", width=max(28, width // 24))[:8]
        y_cursor = int(height * 0.42)
        for line in wrapped:
            draw.text((pad * 1.5, y_cursor), line, fill=(245, 248, 255), font=body_font)
            y_cursor += max(28, width // 32)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        outputs.append(buf.getvalue())
    return outputs


def _openai_size(width: int, height: int) -> str:
    if width > height:
        return "1536x1024"
    if height > width:
        return "1024x1536"
    return "1024x1024"


def _openai_quality(quality: str) -> str:
    return quality if quality in ("low", "medium", "high", "auto") else "high"


def _openai_generate(prompt: str, size: str, quality: str, n: int, model: str) -> list[bytes]:
    settings = get_settings()
    if not settings.openai_api_key:
        raise foundry_http.FoundryError("OPENAI_API_KEY is not configured.")
    width, height = parse_size(size)
    body = {
        "model": resolve_deployment(model),
        "prompt": prompt,
        "size": _openai_size(width, height),
        "quality": _openai_quality(quality),
        "n": max(1, min(n, 4)),
    }
    resp = requests.post(
        "https://api.openai.com/v1/images/generations",
        headers={"Authorization": f"Bearer {settings.openai_api_key}"},
        json=body,
        timeout=300,
    )
    if resp.status_code >= 400:
        raise foundry_http.FoundryError(f"OpenAI Images returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
    out = []
    for item in resp.json().get("data", []):
        raw = base64.b64decode(item["b64_json"]) if item.get("b64_json") else storage.fetch_url(item["url"])
        out.append(imaging.cover_resize(raw, width, height))
    return out


def _openai_edit(prompt: str, ref_images: list[bytes], size: str, quality: str, n: int, model: str, mask: bytes | None) -> list[bytes]:
    settings = get_settings()
    if not settings.openai_api_key:
        raise foundry_http.FoundryError("OPENAI_API_KEY is not configured.")
    width, height = parse_size(size)
    field = "image[]" if len(ref_images) > 1 else "image"
    files = [(field, (f"reference-{i}.png", imaging.to_png(img, max_edge=2048), "image/png")) for i, img in enumerate(ref_images[:8])]
    if mask:
        files.append(("mask", ("mask.png", imaging.to_png(mask, max_edge=2048), "image/png")))
    data = {
        "model": resolve_deployment(model),
        "prompt": prompt,
        "size": _openai_size(width, height),
        "quality": _openai_quality(quality),
        "n": str(max(1, min(n, 4))),
    }
    resp = requests.post(
        "https://api.openai.com/v1/images/edits",
        headers={"Authorization": f"Bearer {settings.openai_api_key}"},
        data=data,
        files=files,
        timeout=300,
    )
    if resp.status_code >= 400:
        raise foundry_http.FoundryError(f"OpenAI Images edit returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
    out = []
    for item in resp.json().get("data", []):
        raw = base64.b64decode(item["b64_json"]) if item.get("b64_json") else storage.fetch_url(item["url"])
        out.append(imaging.cover_resize(raw, width, height))
    return out


def _fal_generate(prompt: str, size: str, quality: str, n: int, model: str) -> list[bytes]:
    settings = get_settings()
    if not settings.fal_key:
        raise foundry_http.FoundryError("FAL_KEY is not configured.")
    width, height = parse_size(size)
    endpoint = resolve_deployment(model)
    payload = {
        "prompt": prompt,
        "image_size": {"width": width, "height": height},
        "num_images": max(1, min(n, 4)),
        "output_format": "png",
    }
    resp = requests.post(
        f"https://fal.run/{endpoint}",
        headers={"Authorization": f"Key {settings.fal_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=300,
    )
    if resp.status_code >= 400:
        raise foundry_http.FoundryError(f"fal.ai ({endpoint}) returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
    items = resp.json().get("images") or []
    if not items:
        raise foundry_http.FoundryError(f"fal.ai ({endpoint}) returned no images.")
    return [imaging.cover_resize(storage.fetch_url(item["url"]), width, height) for item in items]


def _fal_aspect_ratio(width: int, height: int) -> str:
    ratio = width / height
    if ratio >= 1.55:
        return "16:9"
    if ratio >= 1.2:
        return "4:3"
    if ratio <= 0.65:
        return "9:16"
    if ratio <= 0.85:
        return "3:4"
    return "1:1"


def _fal_edit(prompt: str, ref_images: list[bytes], size: str, quality: str, n: int, model: str) -> list[bytes]:
    settings = get_settings()
    if not settings.fal_key:
        raise foundry_http.FoundryError("FAL_KEY is not configured.")
    width, height = parse_size(size)
    endpoint = settings.fal_image_edit_model
    ref_uri = storage.to_data_uri(imaging.to_png(ref_images[0], max_edge=2048), "image/png")
    payload = {
        "prompt": prompt,
        "image_url": ref_uri,
        "aspect_ratio": _fal_aspect_ratio(width, height),
        "num_images": max(1, min(n, 4)),
        "output_format": "png",
    }
    resp = requests.post(
        f"https://fal.run/{endpoint}",
        headers={"Authorization": f"Key {settings.fal_key}", "Content-Type": "application/json"},
        json=payload,
        timeout=300,
    )
    if resp.status_code >= 400:
        raise foundry_http.FoundryError(f"fal.ai edit ({endpoint}) returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
    items = resp.json().get("images") or []
    if not items:
        raise foundry_http.FoundryError(f"fal.ai edit ({endpoint}) returned no images.")
    return [imaging.cover_resize(storage.fetch_url(item["url"]), width, height) for item in items]


def _gemini_aspect_ratio(width: int, height: int) -> str:
    ratio = width / height
    if ratio > 1.3:
        return "16:9"
    if ratio < 0.77:
        return "9:16"
    return "1:1"


def _gemini_generate(prompt: str, size: str, n: int, model: str, refs: list[bytes] | None = None) -> list[bytes]:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise foundry_http.FoundryError("GEMINI_API_KEY is not configured.")
    width, height = parse_size(size)
    target_model = settings.gemini_image_draft_model if (refs or model in ("draft", "gpt-image-2.5-flare")) else resolve_deployment(model)
    n = max(1, min(n, 4))
    headers = {"x-goog-api-key": settings.gemini_api_key, "Content-Type": "application/json"}

    if target_model.startswith("imagen-") and not refs:
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:predict",
            headers=headers,
            json={
                "instances": [{"prompt": prompt}],
                "parameters": {"sampleCount": n, "aspectRatio": _gemini_aspect_ratio(width, height)},
            },
            timeout=300,
        )
        if resp.status_code >= 400:
            raise foundry_http.FoundryError(f"Gemini Imagen returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
        preds = resp.json().get("predictions") or []
        return [imaging.cover_resize(base64.b64decode(p["bytesBase64Encoded"]), width, height) for p in preds if p.get("bytesBase64Encoded")]

    # Gemini native image generation/editing (generateContent)
    out: list[bytes] = []
    for _ in range(n):
        parts: list[dict] = [{"text": f"{prompt}\nOutput aspect ratio: {_gemini_aspect_ratio(width, height)}."}]
        for ref in (refs or [])[:4]:
            parts.append({"inlineData": {"mimeType": "image/png", "data": base64.b64encode(imaging.to_png(ref, max_edge=2048)).decode()}})
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent",
            headers=headers,
            json={"contents": [{"parts": parts}], "generationConfig": {"responseModalities": ["IMAGE"]}},
            timeout=300,
        )
        if resp.status_code >= 400:
            raise foundry_http.FoundryError(f"Gemini image API returned {resp.status_code}: {resp.text[:500]}", resp.status_code)
        found = None
        for cand in resp.json().get("candidates") or []:
            for part in (cand.get("content") or {}).get("parts") or []:
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    found = base64.b64decode(inline["data"])
                    break
            if found:
                break
        if not found:
            raise foundry_http.FoundryError(f"Gemini ({target_model}) returned no image data.")
        out.append(imaging.cover_resize(found, width, height))
    return out


def generate(prompt: str, size: str, quality: str = "medium", n: int = 1, model: str = "final") -> list[bytes]:
    parse_size(size)
    q = _quality(quality)
    provider = get_settings().image_provider
    if provider == "mock":
        return _mock_generate(prompt, size, q, n, model)
    if provider == "fal":
        return _fal_generate(prompt, size, q, n, model)
    if provider == "openai":
        return _openai_generate(prompt, size, q, n, model)
    if provider == "gemini":
        return _gemini_generate(prompt, size, n, model)
    if provider != "foundry":
        raise ValueError(f"Unsupported IMAGE_PROVIDER '{provider}'. Use foundry, fal, openai, gemini, or mock.")
    body = {
        "model": resolve_deployment(model),
        "prompt": prompt,
        "size": size,
        "quality": q,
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
    q = _quality(quality)
    provider = get_settings().image_provider
    if provider == "mock":
        return _mock_generate(prompt, size, q, n, model, refs=images)
    if provider == "fal":
        return _fal_edit(prompt, images, size, q, n, model)
    if provider == "openai":
        return _openai_edit(prompt, images, size, q, n, model, mask)
    if provider == "gemini":
        return _gemini_generate(prompt, size, n, model, refs=images)
    if provider != "foundry":
        raise ValueError(f"Unsupported IMAGE_PROVIDER '{provider}'. Use foundry, fal, openai, gemini, or mock.")
    field = "image[]" if len(images) > 1 else "image"
    files = [(field, (f"reference-{i}.png", imaging.to_png(img, max_edge=2048), "image/png")) for i, img in enumerate(images[:8])]
    if mask:
        files.append(("mask", ("mask.png", imaging.to_png(mask, max_edge=2048), "image/png")))
    data = {
        "model": resolve_deployment(model),
        "prompt": prompt,
        "size": size,
        "quality": q,
        "n": str(max(1, min(n, 4))),
    }
    response = foundry_http.request("POST", f"{get_settings().openai_base}/images/edits", data=data, files=files, timeout=300)
    return [base64.b64decode(item["b64_json"]) for item in response.json().get("data", [])]
