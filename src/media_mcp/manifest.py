"""Project manifests: every generated asset, storyboard pick, video job and usage counter for a project."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, TypeVar

from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError

from . import storage

T = TypeVar("T")

PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
ASSET_ID_RE = re.compile(r"^[a-z]{2,8}-[0-9a-f]{8}$")

EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "video/mp4": "mp4",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "application/x-subrip": "srt",
    "application/json": "json",
}


class ProjectError(ValueError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "project").lower()).strip("-")
    return (slug or "project")[:40]


def validate_project_id(project_id: str) -> str:
    if not project_id or not PROJECT_ID_RE.match(project_id):
        raise ProjectError("project_id must be 3-64 chars of lowercase letters, digits and hyphens.")
    return project_id


def manifest_path(project_id: str) -> str:
    return f"projects/{validate_project_id(project_id)}/manifest.json"


def asset_blob_path(project_id: str, folder: str, asset_id: str, content_type: str) -> str:
    ext = EXTENSIONS.get(content_type, "bin")
    return f"projects/{validate_project_id(project_id)}/{folder}/{asset_id}.{ext}"


def create(title: str, brief: str = "") -> dict[str, Any]:
    project_id = f"{_slug(title)}-{uuid.uuid4().hex[:6]}"
    manifest = {
        "project_id": project_id,
        "title": title or project_id,
        "brief": brief,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "assets": {},
        "storyboards": {},
        "selections": {},
        "jobs": {},
        "usage": {"images": 0, "video_seconds": 0.0, "tts_characters": 0},
    }
    storage.upload_bytes(manifest_path(project_id), json.dumps(manifest, indent=2).encode(), "application/json", overwrite=False)
    return manifest


def load(project_id: str) -> tuple[dict[str, Any], str]:
    try:
        data, etag = storage.download_bytes(manifest_path(project_id))
    except ResourceNotFoundError as exc:
        raise ProjectError(f"Project '{project_id}' was not found. Create one with create_project.") from exc
    return json.loads(data), etag


def get(project_id: str) -> dict[str, Any]:
    return load(project_id)[0]


def update(project_id: str, mutator: Callable[[dict[str, Any]], T], attempts: int = 8) -> T:
    """Apply `mutator` with optimistic concurrency; retries when another call changed the manifest."""
    for _ in range(attempts):
        manifest, etag = load(project_id)
        result = mutator(manifest)
        manifest["updated_at"] = now_iso()
        try:
            storage.upload_bytes(manifest_path(project_id), json.dumps(manifest, indent=2).encode(), "application/json", etag=etag)
            return result
        except ResourceModifiedError:
            continue
    raise ProjectError("The project is busy; retry the call.")


def save_asset(
    project_id: str,
    data: bytes,
    content_type: str,
    kind: str,
    prefix: str,
    folder: str,
    meta: dict[str, Any] | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Upload bytes as a new project asset and register it in the manifest."""
    asset_id = new_id(prefix)
    path = asset_blob_path(project_id, folder, asset_id, content_type)
    storage.upload_bytes(path, data, content_type)
    asset = {
        "id": asset_id,
        "kind": kind,
        "path": path,
        "content_type": content_type,
        "bytes": len(data),
        "created_at": now_iso(),
        "label": label,
        "meta": meta or {},
    }

    def _add(manifest: dict[str, Any]) -> None:
        manifest["assets"][asset_id] = asset

    update(project_id, _add)
    return asset


def find_asset(manifest: dict[str, Any], asset_id: str) -> dict[str, Any]:
    asset = manifest["assets"].get(asset_id)
    if not asset:
        raise ProjectError(f"Asset '{asset_id}' is not in project '{manifest['project_id']}'.")
    return asset


def add_usage(project_id: str, **counters: float) -> None:
    def _add(manifest: dict[str, Any]) -> None:
        for key, value in counters.items():
            manifest["usage"][key] = round(manifest["usage"].get(key, 0) + value, 3)

    update(project_id, _add)


def read_asset_bytes(project_id: str, ref: str) -> tuple[bytes, dict[str, Any] | None]:
    """Resolve an asset id or https URL to bytes. Returns (data, asset-or-None)."""
    ref = (ref or "").strip()
    if ASSET_ID_RE.match(ref):
        asset = find_asset(get(project_id), ref)
        data, _ = storage.download_bytes(asset["path"])
        return data, asset
    own = storage.own_blob_path(ref)
    if own:
        data, _ = storage.download_bytes(own)
        return data, None
    if ref.startswith("https://"):
        return storage.fetch_url(ref), None
    raise ProjectError(f"'{ref}' is neither an asset id in this project nor an https URL.")


def asset_link(project_id: str, ref: str, hours: float = 2) -> str:
    """Short-lived HTTPS link for an asset id (used for fal image-to-video inputs)."""
    if ASSET_ID_RE.match(ref or ""):
        return storage.media_link(find_asset(get(project_id), ref)["path"], hours=hours)
    if (ref or "").startswith("https://"):
        return ref
    raise ProjectError(f"'{ref}' is neither an asset id in this project nor an https URL.")


def reserve_daily_video_seconds(seconds: float, limit: int) -> float:
    """Count requested video seconds against a global daily budget. Returns the new total."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path = f"usage/video-seconds-{day}.json"
    for _ in range(8):
        try:
            data, etag = storage.download_bytes(path)
            total = json.loads(data).get("seconds", 0.0)
        except ResourceNotFoundError:
            total, etag = 0.0, None
        if total + seconds > limit:
            raise ProjectError(
                f"Daily video budget reached ({total:.0f}/{limit}s used). Raise MAX_VIDEO_SECONDS_PER_DAY or try tomorrow."
            )
        body = json.dumps({"seconds": total + seconds}).encode()
        try:
            if etag:
                storage.upload_bytes(path, body, "application/json", etag=etag)
            else:
                storage.upload_bytes(path, body, "application/json", overwrite=False)
            return total + seconds
        except (ResourceModifiedError, ResourceExistsError):
            continue
    raise ProjectError("Could not reserve the daily video budget; retry.")
