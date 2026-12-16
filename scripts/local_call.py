"""Call service functions directly against the provisioned Azure resources (developer identity via az login).

Usage: python scripts/local_call.py <service_function> '<json kwargs>' [--out folder]
Example: python scripts/local_call.py create_project '{"title": "smoke"}'
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

settings = json.loads((ROOT / "src" / "local.settings.json").read_text())["Values"]
os.environ.update({k: v for k, v in settings.items() if v})

from media_mcp import service  # noqa: E402


def main() -> int:
    name, kwargs = sys.argv[1], json.loads(sys.argv[2] if len(sys.argv) > 2 else "{}")
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    result = getattr(service, name)(**kwargs)
    for i, block in enumerate(result.content):
        if block.type == "text":
            print(block.text)
        elif block.type == "image" and out:
            path = out / f"{name}-{i}.jpg"
            path.write_bytes(base64.b64decode(block.data))
            print(f"[image] {path}")
        elif block.type == "resource_link":
            print(f"[link] {block.name}")
            if out and "--download" in sys.argv:
                ext = {"video/mp4": "mp4", "audio/mpeg": "mp3", "audio/wav": "wav", "image/png": "png", "image/jpeg": "jpg",
                       "application/x-subrip": "srt"}.get(block.mime_type or "", "bin")
                safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in block.name)
                urllib.request.urlretrieve(block.uri, out / f"{safe}.{ext}")
                print(f"[downloaded] {out / f'{safe}.{ext}'}")
    return 1 if result.is_error else 0


if __name__ == "__main__":
    sys.exit(main())
