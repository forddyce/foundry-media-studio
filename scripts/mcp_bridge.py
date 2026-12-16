"""Local stdio bridge to the remote Foundry Media Studio MCP server.

Use it for agent runs that cannot complete an interactive Entra sign-in, for example Open Design starting GitHub
Copilot CLI non-interactively. The bridge signs in with your Azure CLI session (Azure CLI is a pre-authorized client
of the server's Entra app), renews the token silently, and relays tools, resources and prompts over stdio.

    az login --tenant <server tenant>
    python scripts/mcp_bridge.py --url https://<app>.azurewebsites.net/runtime/webhooks/mcp \
        --scope https://<app>.azurewebsites.net/runtime/webhooks/mcp/user_impersonation

MCP client configuration (for example ~/.copilot/mcp-config.json):
    "foundry-media-studio": {"type": "local", "command": "<repo>/.venv/Scripts/python.exe",
                             "args": ["<repo>/scripts/mcp_bridge.py", "--url", "...", "--scope", "..."], "tools": ["*"]}
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.server.lowlevel.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from mcp_types import CONNECTION_CLOSED

log = logging.getLogger("mcp_bridge")
RENEW_BEFORE_SECONDS = 300
# Safe to repeat after a dropped connection; anything else may have started paid work, so it is never retried.
READ_ONLY_TOOLS = {"get_guide", "get_project", "get_video", "list_voices"}


class AzureCliTokenAuth(httpx2.Auth):
    """Bearer auth from `az account get-access-token`, cached until shortly before it expires."""

    def __init__(self, scope: str, tenant: str | None = None) -> None:
        self.scope, self.tenant = scope, tenant
        self._token, self._expires_on = "", 0.0
        self._lock = asyncio.Lock()

    def _fetch(self) -> None:
        cmd = ["az", "account", "get-access-token", "--scope", self.scope, "-o", "json"]
        if self.tenant:
            cmd += ["--tenant", self.tenant]
        done = subprocess.run(cmd, capture_output=True, text=True, shell=sys.platform == "win32", timeout=120)
        if done.returncode != 0:
            raise RuntimeError(f"Azure CLI could not get a token for {self.scope} (run `az login`): "
                               f"{done.stderr.strip()[:300]}")
        data = json.loads(done.stdout)
        self._token = data["accessToken"]
        self._expires_on = float(data.get("expires_on") or time.time() + 3000)
        log.info("token renewed; valid for %d min", (self._expires_on - time.time()) / 60)

    def _stale(self) -> bool:
        return not self._token or time.time() > self._expires_on - RENEW_BEFORE_SECONDS

    def sync_auth_flow(self, request):
        if self._stale():
            self._fetch()
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request

    async def async_auth_flow(self, request) -> AsyncGenerator:
        async with self._lock:
            if self._stale():
                await asyncio.to_thread(self._fetch)
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request


class RemoteConnection:
    """One long-lived session to the remote server, owned by a single task so reconnects stay task-safe."""

    def __init__(self, url: str, auth: AzureCliTokenAuth, timeout: float) -> None:
        self.url, self.auth, self.timeout = url, auth, timeout
        self._session: ClientSession | None = None
        self._ready = asyncio.Event()
        self._broken = asyncio.Event()
        self.first: asyncio.Future = asyncio.get_running_loop().create_future()

    async def run(self) -> None:
        delay = 1.0
        while True:
            try:
                async with create_mcp_http_client(timeout=httpx2.Timeout(self.timeout, read=self.timeout),
                                                  auth=self.auth) as http:
                    async with streamable_http_client(self.url, http_client=http) as streams:
                        async with ClientSession(streams[0], streams[1], read_timeout_seconds=self.timeout) as session:
                            init = await session.initialize()
                            self._session, delay = session, 1.0
                            self._broken.clear()
                            self._ready.set()
                            if not self.first.done():
                                self.first.set_result(init)
                            log.info("connected to %s %s", init.server_info.name, init.server_info.version)
                            await self._broken.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # first failure is fatal (e.g. `az login` needed); later ones reconnect
                if not self.first.done():
                    self.first.set_exception(exc)
                    return
                log.warning("remote session lost (%s); reconnecting in %.0fs", exc, delay)
            finally:
                self._ready.clear()
                self._session = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def use(self, op: Callable[[ClientSession], Awaitable[Any]], retry: bool) -> Any:
        for attempt in (1, 2):
            await asyncio.wait_for(self._ready.wait(), timeout=180)
            session = self._session
            try:
                return await op(session)
            except Exception as exc:
                if isinstance(exc, MCPError) and exc.code != CONNECTION_CLOSED:
                    raise  # the server answered (or the call timed out); the session itself is fine
                if self._session is session:
                    self._broken.set()
                if not retry or attempt == 2:
                    raise
                log.info("retrying a read-only request after reconnecting")


def build_server(conn: RemoteConnection, init: Any) -> Server:
    timeout = conn.timeout

    async def list_tools(ctx, params):
        return await conn.use(lambda s: s.list_tools(params=params), retry=True)

    async def call_tool(ctx, params):
        return await conn.use(
            lambda s: s.call_tool(params.name, params.arguments or {}, read_timeout_seconds=timeout),
            retry=params.name in READ_ONLY_TOOLS)

    async def list_resources(ctx, params):
        return await conn.use(lambda s: s.list_resources(params=params), retry=True)

    async def list_resource_templates(ctx, params):
        return await conn.use(lambda s: s.list_resource_templates(params=params), retry=True)

    async def read_resource(ctx, params):
        return await conn.use(lambda s: s.read_resource(str(params.uri)), retry=True)

    async def list_prompts(ctx, params):
        return await conn.use(lambda s: s.list_prompts(params=params), retry=True)

    async def get_prompt(ctx, params):
        return await conn.use(lambda s: s.get_prompt(params.name, params.arguments or {}), retry=True)

    return Server(
        init.server_info.name,
        version=init.server_info.version or "",
        instructions=init.instructions,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_list_resource_templates=list_resource_templates,
        on_read_resource=read_resource,
        on_list_prompts=list_prompts,
        on_get_prompt=get_prompt,
    )


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default=os.environ.get("MCP_SERVER_URL"), help="Remote MCP endpoint URL.")
    parser.add_argument("--scope", default=os.environ.get("MCP_SCOPE"), help="Entra scope of the server's API.")
    parser.add_argument("--tenant", default=os.environ.get("MCP_TENANT_ID"), help="Tenant for `az` (optional).")
    parser.add_argument("--timeout", type=float, default=600, help="Seconds to wait for one remote call.")
    args = parser.parse_args()
    if not args.url or not args.scope:
        parser.error("--url and --scope are required (or set MCP_SERVER_URL and MCP_SCOPE)")

    auth = AzureCliTokenAuth(args.scope, args.tenant)
    conn = RemoteConnection(args.url, auth, args.timeout)
    owner = asyncio.create_task(conn.run())
    try:
        init = await asyncio.wait_for(conn.first, timeout=240)
        server = build_server(conn, init)
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        owner.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await owner
    return 0


if __name__ == "__main__":
    # stdout carries the MCP protocol; diagnostics go to stderr only.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="mcp_bridge: %(message)s")
    log.setLevel(logging.INFO)
    sys.exit(asyncio.run(main()))
