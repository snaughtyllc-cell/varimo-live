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
