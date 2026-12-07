"""Launcher pieces that do not need a web build."""
from __future__ import annotations

import json
import os
import stat
import time

from variant_maker import launch


def test_admin_email_is_stable_and_reused(tmp_path):
    first = launch.ensure_admin(tmp_path)
    second = launch.ensure_admin(tmp_path)
    assert first == second
    marker = json.loads((tmp_path / launch.ADMIN_FILE).read_text())
    assert marker["email"] == first and marker["workspace_id"]

    from variant_maker.server.tenants import TenantStore
    store = TenantStore(str(tmp_path / "tenants.json"))
    assert store.get_user(first).workspace_id == marker["workspace_id"]


def test_admin_email_can_be_overridden(tmp_path, monkeypatch):
    monkeypatch.setenv("VARIMO_LAUNCH_EMAIL", "Ops@Example.COM")
    assert launch.ensure_admin(tmp_path) == "ops@example.com"


def test_grant_is_short_lived_and_verifiable(tmp_path):
    from variant_maker.server.hq_sso import verify_hq_token

    token = launch.sign_grant("s" * 32, "a@x.com")
    claims = verify_hq_token(token, "s" * 32, now=time.time())
    assert claims["email"] == "a@x.com"
    assert claims["exp"] - claims["iat"] <= 60


def test_grant_file_is_0600(tmp_path):
    path = tmp_path / "grant.json"
    launch.write_grant(path, "tok")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert json.loads(path.read_text())["token"] == "tok"


def test_token_is_reused_while_it_is_fresh(tmp_path):
    (tmp_path / "auth").mkdir()
    marker = tmp_path / "auth" / launch.ADMIN_FILE
    ws = "ws_" + "a" * 10
    marker.write_text(json.dumps({"email": "a@x.com", "workspace_id": ws}))
    first = launch.token_for(tmp_path)
    assert launch.token_for(tmp_path) == first


def test_sigterm_asks_the_loop_to_stop(monkeypatch):
    """A signal must set STOP, not kill Python, or the cleanup never runs."""
    import signal

    import variant_maker.launch as launch

    calls = {}
    monkeypatch.setattr(launch.signal, "signal", lambda sig, fn: calls.setdefault(sig, fn))
    monkeypatch.setattr(launch, "STOP", False)
    # Mirror just the wiring, not a whole run.
    launch.signal.signal(signal.SIGTERM, launch._request_stop)
    launch.signal.signal(signal.SIGINT, launch._request_stop)
    assert set(calls) == {signal.SIGTERM, signal.SIGINT}
    calls[signal.SIGTERM](signal.SIGTERM, None)
    assert launch.STOP is True


def test_port_in_use_detects_a_bound_port():
    import socket

    import variant_maker.launch as launch

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        assert launch.port_in_use(port) is True
        s.close()
        assert launch.port_in_use(port) is False


def test_wait_http_gives_up_as_soon_as_stop_is_set(monkeypatch):
    """A quit during startup must not wait out the health timeout."""
    monkeypatch.setattr(launch.time, "time", lambda: 0.0)
    monkeypatch.setattr(launch, "STOP", True)
    calls = []
    monkeypatch.setattr(launch, "httpx", type("H", (), {"get": staticmethod(lambda *a, **k: calls.append(1))}))
    assert launch.wait_http("http://127.0.0.1:1/health", 60) is False
    assert calls == []


def test_wait_http_also_gives_up_when_the_parent_is_gone(monkeypatch):
    monkeypatch.setattr(launch, "STOP", False)
    monkeypatch.setattr(launch.os, "getppid", lambda: 1)
    assert launch.wait_http("http://127.0.0.1:1/health", 60) is False
