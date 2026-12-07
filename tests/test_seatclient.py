"""Launch gate: binding, expiry, rollback, revocation, offline."""
from __future__ import annotations

import json
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from variant_maker import seatclient
from variant_maker.seatclient import SeatClient
from variant_maker.server import licence as lic_mod

KEY = Ed25519PrivateKey.generate()
IID = "a" * 64


@pytest.fixture
def client(tmp_path, monkeypatch):
    from variant_maker.server.licence import public_key_b64

    keys = {"k1": public_key_b64(KEY)}
    # No network in these tests: activation/renewal are exercised elsewhere.
    monkeypatch.setattr(SeatClient, "fetch_keys", lambda self: None)
    c = SeatClient(tmp_path, "http://seat.test", public_keys=keys)
    monkeypatch.setattr(c, "refresh_identity", lambda: IID)
    monkeypatch.setattr(seatclient, "platform_uuid", lambda: "UUID")
    c.save_key("vrm_test")
    return c


def _lease(client, **over):
    now = time.time()
    claims = {
        "v": 1, "kid": "k1", "licence_id": "vrm_test", "seat_id": "s1",
        "install_id": IID, "plan": "agency", "iat": int(now), "exp": int(now + 20 * 86400),
    }
    claims.update(over)
    client._store_lease(lic_mod.sign_lease(claims, KEY))


def test_no_key_is_unlicensed(tmp_path, monkeypatch):
    c = SeatClient(tmp_path, "http://x")
    monkeypatch.setattr(c, "refresh_identity", lambda: IID)
    assert c.check().state == "unlicensed"


def test_no_lease_is_unlicensed(client):
    assert client.check().state == "unlicensed"


def test_valid_lease_is_active(client):
    _lease(client)
    assert client.check().state == "active"


def test_a_copied_folder_fails_on_another_machine(client, monkeypatch):
    _lease(client)
    assert client.check().state == "active"
    monkeypatch.setattr(client, "refresh_identity", lambda: "b" * 64)
    gate = client.check()
    assert gate.state == "blocked"
    assert "different Mac" in gate.reason


def test_expired_lease_blocks(client):
    _lease(client, exp=int(time.time()) - 1)
    assert client.check().state == "blocked"


def test_lease_near_expiry_warns_but_works(client):
    _lease(client, exp=int(time.time() + 3 * 86400))
    assert client.check().state == "offline"


def test_rollback_is_a_gentle_grace(client):
    _lease(client)
    client.check()
    client.clock.bump(time.time() + 10 * 86400)
    assert client.check().state == "grace"


def test_forged_lease_is_blocked(client):
    client.lease_path.write_text(json.dumps({"token": "a.b"}))
    assert client.check().state == "blocked"


def test_unknown_kid_waits_for_a_fetched_key(client, monkeypatch):
    _lease(client, kid="k9")
    assert client.check().state == "blocked"
    from variant_maker.server.licence import public_key_b64
    monkeypatch.setattr(client, "fetch_keys", lambda: client._keys.__setitem__("k9", public_key_b64(KEY)))
    _lease(client, kid="k9")
    assert client.check().state == "active"
