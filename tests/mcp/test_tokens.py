"""Machine tokens: digest-only on disk, capped, revocable."""
from __future__ import annotations

import json
import os
import stat
import time

import pytest

from variant_maker.server import tokens
from variant_maker.server.hq_api import authenticate


def _env() -> dict:
    return {}


def test_mint_stores_only_the_digest():
    env = _env()
    token, fingerprint, expires = tokens.mint_token(env, "ws_1", "a@x.com", 30, now=1000)
    rows = json.loads(env[tokens.ENV_KEYS])
    assert len(rows) == 1
    assert row_token(rows[0]) != token
    assert rows[0]["sha256"] == fingerprint
    assert expires == 1000 + 30 * 86_400
    grant = authenticate(f"Bearer {token}", env[tokens.ENV_KEYS], now=1001)
    assert grant and grant["workspace_id"] == "ws_1" and grant["email"] == "a@x.com"


def row_token(row):
    return json.dumps(row)


def test_mint_prunes_expired_rows():
    env = {tokens.ENV_KEYS: json.dumps([{
        "sha256": "0" * 64, "expires_at": 500, "scope": "varimo:jobs",
        "workspace_id": "old", "email": "o@x.com", "model_scope": "workspace",
    }])}
    tokens.mint_token(env, "ws_2", "b@x.com", 30, now=1000)
    rows = json.loads(env[tokens.ENV_KEYS])
    assert len(rows) == 1
    assert rows[0]["workspace_id"] == "ws_2"


def test_mint_refuses_past_the_hq_ceiling():
    env = {tokens.ENV_KEYS: json.dumps([
        {"sha256": f"{i:064x}", "expires_at": time.time() + 9999,
         "scope": "varimo:jobs", "workspace_id": f"w{i}", "email": f"{i}@x.com"}
        for i in range(tokens.MAX_TOKENS)
    ])}
    with pytest.raises(ValueError):
        tokens.mint_token(env, "ws", "c@x.com")


def test_days_are_clamped():
    env = _env()
    _, _, expiry = tokens.mint_token(env, "ws", "a@x.com", 10_000, now=0)
    assert expiry == tokens.MAX_DAYS * 86_400


def test_revoke_removes_exactly_one():
    env = _env()
    _, first, _ = tokens.mint_token(env, "ws", "a@x.com", now=1)
    _, second, _ = tokens.mint_token(env, "ws", "a@x.com", now=1)
    assert tokens.revoke_token(env, first) is True
    rows = json.loads(env[tokens.ENV_KEYS])
    assert [r["sha256"] for r in rows] == [second]
    assert tokens.revoke_token(env, "f" * 64) is False


def test_plaintext_file_is_0600(tmp_path):
    path = tmp_path / "auth" / "mcp_token"
    tokens.write_plaintext(str(path), "tok", 123.0)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert tokens.read_plaintext(str(path)) == "tok"
    assert tokens.read_plaintext(str(tmp_path / "nope")) is None
