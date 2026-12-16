"""Blob storage helpers: uploads, downloads, signed media links served by the function app, safe URL fetches.

The storage account is private (no public network access), so download links point at the function app's
`/api/media/{path}` route, which verifies an HMAC signature and expiry before streaming the blob.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import socket
import time
from functools import lru_cache
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests
from azure.storage.blob import BlobServiceClient, ContentSettings

from .auth import get_credential
from .config import get_settings

MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
MEDIA_ROUTE = "/api/media/"


@lru_cache(maxsize=1)
def get_service() -> BlobServiceClient:
    settings = get_settings()
    if not settings.blob_endpoint:
        raise RuntimeError("MEDIA_BLOB_ENDPOINT is not configured.")
    return BlobServiceClient(account_url=settings.blob_endpoint, credential=get_credential())


def _container():
    return get_service().get_container_client(get_settings().container)


def upload_bytes(path: str, data: bytes, content_type: str, etag: str | None = None, overwrite: bool = True) -> str:
    blob = _container().get_blob_client(path)
    kwargs = {"overwrite": overwrite, "content_settings": ContentSettings(content_type=content_type)}
    if etag:
        from azure.core import MatchConditions

        kwargs.update(etag=etag, match_condition=MatchConditions.IfNotModified)
    result = blob.upload_blob(data, **kwargs)
    return result.get("etag", "")


def download_bytes(path: str) -> tuple[bytes, str]:
    """Return (content, etag)."""
    downloader = _container().get_blob_client(path).download_blob()
    return downloader.readall(), downloader.properties.etag


def blob_properties(path: str):
    return _container().get_blob_client(path).get_blob_properties()


def download_range(path: str, offset: int, length: int) -> bytes:
    return _container().get_blob_client(path).download_blob(offset=offset, length=length).readall()


# ---------------------------------------------------------------------------
# Signed links
# ---------------------------------------------------------------------------

def _secret() -> bytes:
    secret = os.environ.get("MEDIA_LINK_SECRET", "")
    if len(secret) < 16:
        raise RuntimeError("MEDIA_LINK_SECRET is not configured.")
    return secret.encode()


def public_base_url() -> str:
    override = os.environ.get("PUBLIC_BASE_URL")
    if override:
        return override.rstrip("/")
    host = os.environ.get("WEBSITE_HOSTNAME", "localhost:7071")
    scheme = "http" if host.startswith(("localhost", "127.")) else "https"
    return f"{scheme}://{host}"


def _signature(path: str, expires: int) -> str:
    digest = hmac.new(_secret(), f"{path}\n{expires}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def media_link(path: str, hours: float = 24) -> str:
    """Read-only HTTPS link to a project blob that expires after `hours` (max 48)."""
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


def fetch_url(url: str, headers: dict[str, str] | None = None, timeout: int = 120) -> bytes:
    """Download an HTTPS URL with SSRF and size protections. Headers are dropped on cross-host redirects."""
    original_host = urlparse(url).hostname
    for _ in range(5):
        _check_url(url)
        send_headers = headers if urlparse(url).hostname == original_host else None
        response = requests.get(url, headers=send_headers or {}, stream=True, timeout=timeout, allow_redirects=False)
        if response.is_redirect:
            url = requests.compat.urljoin(url, response.headers["Location"])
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
