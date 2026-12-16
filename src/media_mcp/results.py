"""Build MCP tool results: readable summary + structured JSON + optional thumbnails and resource links."""

from __future__ import annotations

import base64
import json
from typing import Any

from mcp.types import CallToolResult, ImageContent, ResourceLink, TextContent


def ok(summary: str, data: dict[str, Any], thumbnails: list[bytes] | None = None, links: list[dict[str, str]] | None = None) -> CallToolResult:
    content: list[Any] = [TextContent(type="text", text=f"{summary}\n\n```json\n{json.dumps(data, indent=2)}\n```")]
    for thumb in thumbnails or []:
        content.append(ImageContent(type="image", data=base64.b64encode(thumb).decode(), mimeType="image/jpeg"))
    for link in links or []:
        content.append(
            ResourceLink(
                type="resource_link",
                uri=link["url"],
                name=link["name"],
                mimeType=link.get("mime_type"),
                description=link.get("description"),
            )
        )
    return CallToolResult(content=content, structured_content=data)


def error(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=f"Error: {message}")], is_error=True)
