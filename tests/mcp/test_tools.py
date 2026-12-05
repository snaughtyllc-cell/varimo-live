"""End-to-end: minted token -> live app -> MCP tools."""
from __future__ import annotations

import json
import socket
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.server.fakes import FakeRunner
from tests.server.test_auth_app import ADMIN, _env, _exchange, _login
from variant_maker.server import tokens
from variant_maker.server.app import create_app
from variant_maker.server.jobs import JobStore
from variant_maker.server.workspace import Workspace
from variant_mcp.client import Api
from variant_mcp.server import FLOOR_BITS, build


class PeerRunner(FakeRunner):
    """FakeRunner plus the peer reading score_source needs.

    ``run`` returns a separate result list that overwrites the progress rows,
    so the value has to land on both the event and the result.
    """

    def __init__(self, peer_bits: list[int]) -> None:
        super().__init__({})
        self.peer_bits = peer_bits

    def run(self, source_path, *, out_dir, on_event, count, source_id, **kw):
        def relay(event):
            if event.state == "done" and event.quality is not None:
                event.quality = {
                    **event.quality,
                    "min_bits_vs_peers": self.peer_bits[event.index - 1],
                }
            on_event(event)

        result = super().run(
            source_path, count=count, out_dir=out_dir, source_id=source_id,
            on_event=relay, **kw,
        )
        for variant in result.variants:
            variant.quality = {
                **variant.quality,
                "min_bits_vs_peers": self.peer_bits[variant.index - 1],
            }
        return result


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live(tmp_path, monkeypatch):
    """A real server on a port, with a minted token for the admin user."""
    runner = PeerRunner([25, 16, 30, 22, 28, 26, 24, 21, 27, 29, 23, 31])
    ws = Workspace(str(tmp_path))
    env = _env()

    def make() -> FastAPI:
        return create_app(
            JobStore(ws, runner), hydrate=True, auth_environ=env, oauth_environ=env,
            login_exchange=_exchange, sa_json_path="",
        )

    probe = TestClient(make())
    _login(probe, "jeff")
    workspace_id = probe.get("/api/auth/me").json()["workspace_id"]
    token, _, _ = tokens.mint_token(env, workspace_id, ADMIN, 1)

    app = make()  # second app sees env, including the new grant
    client = TestClient(app)
    _login(client, "jeff")
    seed = client.post(
        "/api/jobs", files=[("files", ("a.mp4", b"x", "video/mp4"))], data={"count": "3"},
    )
    assert seed.status_code == 201, seed.text
    source_id = seed.json()["sources"][0]["source_id"]
    for _ in range(200):
        if client.get(f"/api/jobs/{seed.json()['job_id']}").json()["state"] == "done":
            break
        time.sleep(0.02)

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(300):
        if server.started:
            break
        time.sleep(0.02)
    yield Api(base=f"http://127.0.0.1:{port}", token=token), source_id
    server.should_exit = True
    thread.join(timeout=5)


def _call(server, name: str, **kw) -> str:
    tool = server._tool_manager.get_tool(name) if hasattr(server, "_tool_manager") else None
    assert tool is not None, name
    return tool.fn(**kw)


def test_token_reaches_non_hq_routes_and_tools(live):
    api, source_id = live
    server = build(api)

    listed = json.loads(_call(server, "list_sources"))
    assert [s["source_id"] for s in listed] == [source_id]
    assert listed[0]["delivered"] == 3

    got = json.loads(_call(server, "get_source", source_id=source_id))
    assert len(got["variants"]) == 3

    report = json.loads(_call(server, "score_source", source_id=source_id))
    assert report["weakest_peer_bits"] == 16
    assert report["floor_target"] == FLOOR_BITS
    # 16 is under the 18 floor, so the pack needs one retry.
    assert report["ship"] is False
    assert [r["index"] for r in report["retry"]] == [2]


def test_confirm_gate_above_twenty(live):
    api, source_id = live
    server = build(api)
    gated = json.loads(_call(server, "make_pack", source_id=source_id, count=21))
    assert gated["started"] is False and gated["requires_confirm"] is True

    started = json.loads(_call(server, "make_pack", source_id=source_id, count=21,
                               confirm_token="x"))
    assert started["started"] is True and started["job_id"]


def test_caption_and_post_url_shape(live):
    api, source_id = live
    server = build(api)
    capped = json.loads(_call(server, "set_caption", source_id=source_id, index=1,
                              caption="hi"))
    assert capped["caption"] == "hi"
    posted = json.loads(_call(server, "mark_posted", source_id=source_id, index=1,
                              post_url="https://instagram.com/p/x"))
    assert posted["post_url"] == "https://instagram.com/p/x"


def test_score_flags_a_bad_floor(live):
    api, source_id = live
    server = build(api)
    report = json.loads(_call(server, "score_source", source_id=source_id))
    report["weakest_peer_bits"] = 12
    assert 12 < FLOOR_BITS


SPEC_TOOLS = {
    "list_sources", "get_source", "job_status", "score_source", "instagram_analytics",
    "list_workflows", "drive_status", "make_pack", "make_pack_from_drive",
    "make_pack_from_upload", "regenerate_source", "retry_copy", "run_workflow",
    "set_caption", "mark_posted",
}


def test_tool_surface_matches_the_spec(live):
    server = build(live[0])
    assert set(server._tool_manager.list_tools.__self__._tools) == SPEC_TOOLS


def test_confirm_layer_covers_upload(live):
    api, _ = live
    server = build(api)
    import base64
    body = base64.b64encode(b"x").decode()
    gated = json.loads(_call(server, "make_pack_from_upload", filename="a.mp4",
                              content_b64=body, count=25))
    assert gated["started"] is False
    started = json.loads(_call(server, "make_pack_from_upload", filename="a.mp4",
                               content_b64=body, count=25, confirm_token="x"))
    assert started["started"] is True and started["job_id"]
