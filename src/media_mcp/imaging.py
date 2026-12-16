"""Pillow helpers: thumbnails, format conversion, exact-size cover crops."""

from __future__ import annotations

import io

from PIL import Image, ImageOps


def open_image(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    return ImageOps.exif_transpose(image)


def to_png(data: bytes, max_edge: int | None = None) -> bytes:
    image = open_image(data)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    if max_edge and max(image.size) > max_edge:
        image.thumbnail((max_edge, max_edge), Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def thumbnail_jpeg(data: bytes, max_edge: int = 512, quality: int = 80) -> bytes:
    image = open_image(data).convert("RGB")
    image.thumbnail((max_edge, max_edge), Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=quality, optimize=True)
    return out.getvalue()


def cover_resize(data: bytes, width: int, height: int) -> bytes:
    """Center-crop to the target aspect ratio, then resize to exactly width x height (PNG)."""
    image = open_image(data).convert("RGB")
    fitted = ImageOps.fit(image, (width, height), method=Image.LANCZOS, centering=(0.5, 0.5))
    out = io.BytesIO()
    fitted.save(out, format="PNG", optimize=True)
    return out.getvalue()


def size_of(data: bytes) -> tuple[int, int]:
    return open_image(data).size
