"""Storage helpers: Azure Blob Storage (cloud) or local filesystem (hybrid/local), signed media links, safe URL fetches.

In Azure, the storage account is private (no public network access), so download links point at `/api/media/{path}`,
which verifies an HMAC signature and expiry before streaming the blob. In local mode, the same HMAC-signed route
streams files from `LOCAL_STORAGE_DIR` (zero cloud hosting cost).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import secrets
import socket
import threading
import time
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from azure.storage.blob import BlobServiceClient, ContentSettings

from .auth import get_credential
from .config import get_settings

MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
MEDIA_ROUTE = "/api/media/"

_local_lock = threading.Lock()


def _is_local() -> bool:
    return get_settings().storage_backend == "local"


def _local_root() -> Path:
    root = Path(get_settings().local_storage_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _local_path(path: str) -> Path:
    clean = path.lstrip("/")
    if not clean or ".." in Path(clean).parts:
        raise ValueError(f"Invalid storage path: {path}")
    root = _local_root()
    target = (root / clean).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Storage path escapes root: {path}") from exc
    return target


def _local_meta_path(path: str) -> Path:
    clean = path.lstrip("/")
    return (_local_root() / ".meta" / f"{clean}.json").resolve()


def _local_etag(data: bytes) -> str:
    return f'"{hashlib.sha256(data).hexdigest()[:24]}"'


@lru_cache(maxsize=1)
def get_service() -> BlobServiceClient:
    settings = get_settings()
    if not settings.blob_endpoint:
        raise RuntimeError("MEDIA_BLOB_ENDPOINT is not configured.")
    return BlobServiceClient(account_url=settings.blob_endpoint, credential=get_credential())


def _container():
    return get_service().get_container_client(get_settings().container)


def upload_bytes(path: str, data: bytes, content_type: str, etag: str | None = None, overwrite: bool = True) -> str:
    if _is_local():
        with _local_lock:
            target = _local_path(path)
            meta_file = _local_meta_path(path)
            if target.exists():
                if not overwrite:
                    raise ResourceExistsError(f"Asset already exists: {path}")
                if etag:
                    current_etag = _local_etag(target.read_bytes())
                    if current_etag != etag:
                        raise ResourceModifiedError(f"Asset modified concurrently: {path}")
            elif etag:
                raise ResourceModifiedError(f"Asset missing for conditional update: {path}")
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(target.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
            new_etag = _local_etag(data)
            meta_file.parent.mkdir(parents=True, exist_ok=True)
            meta_file.write_text(json.dumps({"content_type": content_type, "etag": new_etag}), encoding="utf-8")
            return new_etag
    blob = _container().get_blob_client(path)
    kwargs = {"overwrite": overwrite, "content_settings": ContentSettings(content_type=content_type)}
    if etag:
        from azure.core import MatchConditions

        kwargs.update(etag=etag, match_condition=MatchConditions.IfNotModified)
    result = blob.upload_blob(data, **kwargs)
    return result.get("etag", "")


def download_bytes(path: str) -> tuple[bytes, str]:
    """Return (content, etag)."""
    if _is_local():
        target = _local_path(path)
        if not target.is_file():
            raise ResourceNotFoundError(f"Not found: {path}")
        data = target.read_bytes()
        return data, _local_etag(data)
    downloader = _container().get_blob_client(path).download_blob()
    return downloader.readall(), downloader.properties.etag


def blob_properties(path: str):
    if _is_local():
        target = _local_path(path)
        if not target.is_file():
            raise ResourceNotFoundError(f"Not found: {path}")
        content_type = None
        meta_file = _local_meta_path(path)
        if meta_file.is_file():
            try:
                content_type = json.loads(meta_file.read_text(encoding="utf-8")).get("content_type")
            except (OSError, ValueError):
                content_type = None
        if not content_type:
            content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return SimpleNamespace(
            size=target.stat().st_size,
            content_settings=SimpleNamespace(content_type=content_type),
        )
    return _container().get_blob_client(path).get_blob_properties()


def download_range(path: str, offset: int, length: int) -> bytes:
    if _is_local():
        target = _local_path(path)
        if not target.is_file():
            raise ResourceNotFoundError(f"Not found: {path}")
        with target.open("rb") as fh:
            fh.seek(offset)
            return fh.read(length)
    return _container().get_blob_client(path).download_blob(offset=offset, length=length).readall()


def local_file_path(path: str) -> Path | None:
    """Return the resolved local Path when using local storage, or None for Azure."""
    return _local_path(path) if _is_local() else None


# ---------------------------------------------------------------------------
# Signed links
# ---------------------------------------------------------------------------

def _secret() -> bytes:
    secret = os.environ.get("MEDIA_LINK_SECRET", "")
    if len(secret) >= 16:
        return secret.encode()
    if _is_local():
        secret_file = _local_root() / ".media_link_secret"
        with _local_lock:
            if secret_file.is_file():
                stored = secret_file.read_text(encoding="utf-8").strip()
                if len(stored) >= 16:
                    return stored.encode()
            generated = secrets.token_urlsafe(32)
            secret_file.write_text(generated, encoding="utf-8")
            try:
                os.chmod(secret_file, 0o600)
            except OSError:
                pass
            return generated.encode()
    raise RuntimeError("MEDIA_LINK_SECRET is not configured.")


def public_base_url() -> str:
    override = os.environ.get("PUBLIC_BASE_URL")
    if override:
        return override.rstrip("/")
    host = os.environ.get("WEBSITE_HOSTNAME", "127.0.0.1:8765" if _is_local() else "localhost:7071")
    scheme = "http" if host.startswith(("localhost", "127.")) else "https"
    return f"{scheme}://{host}"


def is_local_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")


def to_data_uri(data: bytes, content_type: str = "image/png") -> str:
    return f"data:{content_type};base64,{base64.b64encode(data).decode()}"


def _signature(path: str, expires: int) -> str:
    digest = hmac.new(_secret(), f"{path}\n{expires}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def media_link(path: str, hours: float = 24) -> str:
    """Read-only link to a project asset that expires after `hours` (max 48)."""
    hours = max(0.25, min(hours, 48))
    expires = int(time.time() + hours * 3600)
    return f"{public_base_url()}{MEDIA_ROUTE}{quote(path)}?exp={expires}&sig={_signature(path, expires)}"


def verify_link(path: str, expires: str, signature: str) -> bool:
    try:
        exp = int(expires)
    except (TypeError, ValueError):
        return False
    if exp < time.time() or not path.startswith("projects/") or ".." in path:
        return False
    return hmac.compare_digest(_signature(path, exp), signature or "")


def own_blob_path(url: str) -> str | None:
    """If `url` is one of this app's media links (or a direct blob URL), return the blob path."""
    parsed = urlparse(url)
    if parsed.path.startswith(MEDIA_ROUTE) and parsed.netloc == urlparse(public_base_url()).netloc:
        path = unquote(parsed.path[len(MEDIA_ROUTE):])
        query = parse_qs(parsed.query)
        if verify_link(path, query.get("exp", [""])[0], query.get("sig", [""])[0]):
            return path
        raise ValueError("The media link is invalid or expired; call get_project for fresh links.")
    if get_settings().blob_endpoint:
        own = urlparse(get_settings().blob_endpoint)
        prefix = f"/{get_settings().container}/"
        if parsed.hostname == own.hostname and parsed.path.startswith(prefix):
            return unquote(parsed.path[len(prefix):])
    return None


# ---------------------------------------------------------------------------
# External downloads
# ---------------------------------------------------------------------------

def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def _check_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Only https:// URLs are supported.")
    if not _is_public_host(parsed.hostname):
        raise ValueError("URL host is not allowed.")


def fetch_url(url: str, headers: dict[str, str] | None = None, timeout: int = 120, retries: int = 3) -> bytes:
    """Download an HTTPS URL with SSRF, size protections, and transient network retries."""
    original_host = urlparse(url).hostname
    last_exc: Exception | None = None
    for attempt in range(max(1, retries)):
        cur_url = url
        try:
            for _ in range(5):
                _check_url(cur_url)
                send_headers = headers if urlparse(cur_url).hostname == original_host else None
                response = requests.get(
                    cur_url,
                    headers=send_headers or {},
                    stream=True,
                    timeout=(min(30, timeout), timeout),
                    allow_redirects=False,
                )
                if response.is_redirect:
                    cur_url = requests.compat.urljoin(cur_url, response.headers["Location"])
                    response.close()
                    continue
                with response:
                    response.raise_for_status()
                    chunks, total = [], 0
                    for chunk in response.iter_content(1024 * 1024):
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise ValueError("Download exceeds the size limit.")
                        chunks.append(chunk)
                return b"".join(chunks)
            raise ValueError("Too many redirects.")
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
    assert last_exc is not None
    raise last_exc
