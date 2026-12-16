"""Minimal MCP client for testing the server locally or in Azure.

Examples:
  python scripts/mcp_client.py --url http://localhost:7071/runtime/webhooks/mcp list
  python scripts/mcp_client.py --remote call create_project '{"title": "smoke test"}'
  python scripts/mcp_client.py --remote call get_video '{"project_id": "...", "job_id": "..."}' --out ads/work --download
  python scripts/mcp_client.py --remote read media://catalog

--remote reads MCP_SERVER_URL and MCP_SCOPE from `azd env get-values` and gets an Entra token with Azure CLI.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


def azd_values() -> dict[str, str]:
    out = subprocess.run(["azd", "env", "get-values"], capture_output=True, text=True, check=True, shell=sys.platform == "win32").stdout
    values = {}
    for line in out.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"')
    return values


def cli_token(scope: str) -> str:
    return subprocess.run(
        ["az", "account", "get-access-token", "--scope", scope, "--query", "accessToken", "-o", "tsv"],
        capture_output=True, text=True, check=True, shell=sys.platform == "win32",
    ).stdout.strip()


def save_outputs(result, out_dir: Path | None, download: bool) -> None:
    for i, block in enumerate(getattr(result, "content", []) or []):
        kind = getattr(block, "type", "")
        if kind == "text":
            print(block.text)
        elif kind == "image" and out_dir:
            ext = "jpg" if "jpeg" in block.mime_type else block.mime_type.split("/")[-1]
            path = out_dir / f"thumb-{i}.{ext}"
            path.write_bytes(base64.b64decode(block.data))
            print(f"[image saved] {path}")
        elif kind == "resource_link":
            print(f"[link] {block.name}: {block.uri[:120]}...")
            if download and out_dir:
                ext = {"video/mp4": "mp4", "audio/mpeg": "mp3", "audio/wav": "wav", "image/png": "png",
                       "image/jpeg": "jpg", "application/x-subrip": "srt"}.get(block.mime_type or "", "bin")
                safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in block.name)
                path = out_dir / f"{safe}.{ext}"
                urllib.request.urlretrieve(block.uri, path)
                print(f"[downloaded] {path}")
    if getattr(result, "is_error", False):
        print("TOOL RETURNED AN ERROR", file=sys.stderr)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--scope")
    parser.add_argument("--remote", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("command", choices=["list", "call", "read", "prompt"])
    parser.add_argument("name", nargs="?")
    parser.add_argument("arguments", nargs="?", default="{}")
    args = parser.parse_args()

    url, headers = args.url, {}
    if args.remote:
        values = azd_values()
        url = url or values["MCP_SERVER_URL"]
        scope = args.scope or values["MCP_SCOPE"]
        headers["Authorization"] = f"Bearer {cli_token(scope)}"
    elif args.scope:
        headers["Authorization"] = f"Bearer {cli_token(args.scope)}"
    if not url:
        parser.error("--url or --remote is required")
    out_dir = Path(args.out) if args.out else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    import httpx2

    client = create_mcp_http_client(headers=headers, timeout=httpx2.Timeout(args.timeout, read=args.timeout))
    async with streamable_http_client(url, http_client=client) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write, read_timeout_seconds=args.timeout) as session:
            init = await session.initialize()
            if args.command == "list":
                print(f"server: {init.server_info.name} {init.server_info.version}")
                print(f"instructions: {(init.instructions or '')[:200]}...")
                tools = await session.list_tools()
                print("tools:", [t.name for t in tools.tools])
                prompts = await session.list_prompts()
                print("prompts:", [p.name for p in prompts.prompts])
                resources = await session.list_resources()
                print("resources:", [str(r.uri) for r in resources.resources])
                templates = await session.list_resource_templates()
                print("templates:", [t.uri_template for t in templates.resource_templates])
            elif args.command == "call":
                result = await session.call_tool(args.name, json.loads(args.arguments), read_timeout_seconds=args.timeout)
                save_outputs(result, out_dir, args.download)
                return 1 if getattr(result, "is_error", False) else 0
            elif args.command == "read":
                result = await session.read_resource(args.name)
                for item in result.contents:
                    print(getattr(item, "text", "")[:4000])
            elif args.command == "prompt":
                result = await session.get_prompt(args.name, json.loads(args.arguments))
                for message in result.messages:
                    print(getattr(message.content, "text", message.content))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # guide/tool text contains non-ASCII (arrows) that cp1252 consoles cannot print
    sys.exit(asyncio.run(main()))
