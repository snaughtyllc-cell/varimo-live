"""Real stdio: the SDK's own client spawns `variant-mcp` and lists tools."""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import types
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route


def _fake_api() -> Starlette:
    async def gallery(_request):
        return JSONResponse([{
            "source_id": "src_1", "filename": "a.mp4", "requested": 2, "delivered": 2,
            "failed": 0, "created_utc": "2026-12-01T00:00:00Z", "job_id": "j1",
            "variants": [
                {"index": 1, "status": "ok", "quality": {"bits": 25, "min_bits_vs_peers": 22}},
                {"index": 2, "status": "ok", "quality": {"bits": 24, "min_bits_vs_peers": 22}},
            ],
        }])

    async def health(_request):
        return JSONResponse({"status": "ok"})

    return Starlette(routes=[Route("/api/gallery", gallery), Route("/api/health", health)])


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.anyio
async def test_stdio_lists_tools_and_scores(tmp_path):
    port = _port()
    server = uvicorn.Server(uvicorn.Config(_fake_api(), host="127.0.0.1", port=port,
                                           log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(300):
        if server.started:
            break
        time.sleep(0.02)

    token_file = tmp_path / "mcp_token"
    token_file.write_text(json.dumps({"token": "tok"}))
    env = {
        "VARIANT_API": f"http://127.0.0.1:{port}",
        "VARIANT_MCP_TOKEN_FILE": str(token_file),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
    }
    params = StdioServerParameters(
        command=".venv/bin/python", args=["-m", "variant_mcp.server"], env=env,
        cwd="/Users/jefftingling/varimo-diagnosis-20261114/repo",
    )
    try:
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = {t.name for t in tools.tools}
                assert "score_source" in names
                result = await session.call_tool("score_source", {"source_id": "src_1"})
                text = result.content[0]
                assert isinstance(text, types.TextContent)
                report = json.loads(text.text)
                assert report["weakest_peer_bits"] == 22
                assert report["ship"] is True
    finally:
        server.should_exit = True
        thread.join(timeout=5)
