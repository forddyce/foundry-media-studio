"""Keyless credentials: managed identity in Azure, developer identity (az login) locally."""

from __future__ import annotations

import threading
import time
from functools import lru_cache

from azure.core.credentials import AccessToken
from azure.identity import DefaultAzureCredential

from .config import get_settings

COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"

_lock = threading.Lock()
_token_cache: dict[str, AccessToken] = {}


@lru_cache(maxsize=1)
def get_credential() -> DefaultAzureCredential:
    client_id = get_settings().managed_identity_client_id or None
    return DefaultAzureCredential(
        managed_identity_client_id=client_id,
        exclude_interactive_browser_credential=True,
    )


def get_token(scope: str = COGNITIVE_SCOPE) -> str:
    """Return a cached bearer token, refreshing five minutes before expiry."""
    with _lock:
        cached = _token_cache.get(scope)
        if cached and cached.expires_on - 300 > time.time():
            return cached.token
        token = get_credential().get_token(scope)
        _token_cache[scope] = token
        return token.token


def bearer_headers(scope: str = COGNITIVE_SCOPE) -> dict[str, str]:
    return {"Authorization": f"Bearer {get_token(scope)}"}
