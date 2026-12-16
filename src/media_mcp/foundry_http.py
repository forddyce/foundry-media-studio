"""HTTP calls to Foundry with bearer auth, retries on throttling and clear error messages."""

from __future__ import annotations

import random
import time
from typing import Any

import requests

from .auth import bearer_headers

RETRY_STATUS = {408, 429, 500, 502, 503, 504}


class FoundryError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _error_text(response: requests.Response) -> str:
    try:
        body = response.json()
        err = body.get("error", body)
        if isinstance(err, dict):
            return str(err.get("message") or err.get("detail") or err)[:800]
        return str(err)[:800]
    except ValueError:
        return response.text[:800]


def request(
    method: str,
    url: str,
    *,
    json: Any = None,
    data: Any = None,
    files: Any = None,
    headers: dict[str, str] | None = None,
    auth: bool = True,
    timeout: float = 180,
    attempts: int = 4,
) -> requests.Response:
    """Send a request; retry transient failures honoring Retry-After; raise FoundryError otherwise."""
    last: requests.Response | None = None
    for attempt in range(attempts):
        send_headers = dict(headers or {})
        if auth:
            send_headers.update(bearer_headers())
        try:
            response = requests.request(method, url, json=json, data=data, files=files, headers=send_headers, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if attempt == attempts - 1:
                raise FoundryError(f"Network error calling Foundry: {exc}") from exc
            time.sleep(min(30, 2**attempt + random.random()))
            continue
        if response.status_code < 400:
            return response
        last = response
        if response.status_code in RETRY_STATUS and attempt < attempts - 1:
            retry_after = response.headers.get("retry-after-ms") or response.headers.get("Retry-After")
            try:
                delay = float(retry_after) / (1000 if "retry-after-ms" in response.headers else 1)
            except (TypeError, ValueError):
                delay = 2 ** (attempt + 1)
            time.sleep(min(max(delay, 1.0), 45) + random.random())
            continue
        break
    assert last is not None
    hint = ""
    if last.status_code == 429:
        hint = " The deployment is rate limited; wait a minute or raise its capacity/quota."
    elif last.status_code in (401, 403):
        hint = " Check that the function identity has Cognitive Services User and Foundry User roles on the Foundry account."
    raise FoundryError(f"Foundry returned {last.status_code}: {_error_text(last)}.{hint}", last.status_code)
