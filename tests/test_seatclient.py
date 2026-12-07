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
    c = SeatClient(tmp_path, "http://seat.test", public_keys=keys)
    # Patch the instance, not the class, so a test can still call the real method.
    monkeypatch.setattr(c, "fetch_keys", lambda: None)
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
    # Write raw so the unknown-kid case can prove check() rejects it before a fetch.
    client.lease_path.write_text(
        json.dumps({"token": lic_mod.sign_lease(claims, KEY), "exp": claims["exp"],
                    "iat": claims["iat"]})
    )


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


def test_activation_through_the_routes_stores_a_lease_that_later_verifies(tmp_path, monkeypatch):
    """Crosses the trust boundary: real routes, bundled key, fetch_keys disabled.

    A key mismatch or a stale .pyc looked exactly like "active" until the next
    launch; fetch_keys() hides it by adding the server's key to the trust set.
    """
    from fastapi.testclient import TestClient

    from tests.server.fakes import FakeRunner
    from tests.server.test_auth_app import ADMIN
    from variant_maker.server.app import create_app
    from variant_maker.server.jobs import JobStore
    from variant_maker.server.licence import load_private_key, public_key_b64
    from variant_maker.server.workspace import Workspace
    from variant_maker.server.tenants import ADMIN_EMAIL_ENV

    env = {ADMIN_EMAIL_ENV: ADMIN, "VARIANT_AUTH_SECRET": "s"}
    key_file = tmp_path / "lease-key.pem"
    priv = load_private_key(str(key_file))
    monkeypatch.setenv("VARIMO_LEASE_KEY_PEM", str(key_file))
    app = create_app(
        JobStore(Workspace(str(tmp_path / "data")), FakeRunner({})),
        hydrate=False, auth_environ=env, oauth_environ=env, sa_json_path="", billing_environ=env,
    )
    api = TestClient(app)
    licence_row = __import__(
        "variant_maker.server.licence", fromlist=["LicenceStore"],
    ).LicenceStore(f"{tmp_path}/data/licences.json").issue(
        plan="agency", max_seats=1, email=ADMIN.lower(), paid_through=time.time() + 90 * 86400,
    )

    client = SeatClient(tmp_path / "seat", "http://seat", public_keys={"k1": public_key_b64(priv)})
    monkeypatch.setattr(client, "refresh_identity", lambda: IID)
    monkeypatch.setattr(SeatClient, "fetch_keys", lambda self: None)
    client.save_key(licence_row.key)

    import httpx
    real_post = httpx.post
    monkeypatch.setattr(
        httpx, "post", lambda url, **kw: api.post(url.replace("http://seat", ""), **kw),
    )
    try:
        assert client.activate().state == "active"
    finally:
        monkeypatch.setattr(httpx, "post", real_post)

    # The next launch must verify with fetch_keys disabled.
    assert client.check().state == "active"


def test_a_fetched_key_is_cached_so_the_lease_verifies_offline(client, monkeypatch):
    """The key that activated must survive a restart with the server unreachable."""
    from variant_maker.server.licence import public_key_b64

    class Resp:
        def json(self):
            return {"kid": "k1", "key": public_key_b64(KEY)}

    monkeypatch.setattr(seatclient.httpx, "get", lambda *a, **k: Resp())
    client = SeatClient(client.dir, "http://seat")  # unpatched, like a fresh launch
    client.save_key("vrm_test")
    SeatClient.fetch_keys(client)  # instance patch leaves the real method visible
    assert (client.dir / "keys.json").is_file()

    _lease(client)
    fresh = SeatClient(client.dir, "http://seat")  # no keys passed in
    assert fresh._keys == {"k1": public_key_b64(KEY)}
    monkeypatch.setattr(fresh, "refresh_identity", lambda: IID)
    monkeypatch.setattr(SeatClient, "fetch_keys", lambda self: None)
    assert fresh.check().state == "active"


def test_a_fetched_key_cannot_outvote_a_pinned_one(tmp_path, monkeypatch):
    """A hosts-file server must not be able to mint its own signing key."""
    from variant_maker.server.licence import public_key_b64

    pinned = {"k1": public_key_b64(KEY)}
    c = SeatClient(tmp_path, "http://fake", public_keys=pinned)
    rogue = Ed25519PrivateKey.generate()

    class Resp:
        def json(self):
            return {"kid": "k1", "key": public_key_b64(rogue)}

    monkeypatch.setattr(seatclient.httpx, "get", lambda *a, **k: Resp())
    c.fetch_keys()
    assert c._keys["k1"] == public_key_b64(KEY)


def test_an_unknown_kid_is_not_adopted_when_keys_are_pinned(tmp_path, monkeypatch):
    from variant_maker.server.licence import public_key_b64

    c = SeatClient(tmp_path, "http://fake", public_keys={"k1": public_key_b64(KEY)})

    class Resp:
        def json(self):
            return {"kid": "k9", "key": public_key_b64(Ed25519PrivateKey.generate())}

    monkeypatch.setattr(seatclient.httpx, "get", lambda *a, **k: Resp())
    c.fetch_keys()
    assert "k9" not in c._keys


def test_a_rolled_back_clock_still_expires_the_lease(client):
    """Setting the clock back must not extend a lease that already ran out."""
    expired_but_clock_is_early = int(time.time()) - 10 * 86400
    _lease(client, iat=expired_but_clock_is_early - 86400, exp=expired_but_clock_is_early)
    client.clock.bump(time.time())  # high water is "now"
    gate = client.check()
    assert gate.state == "blocked"
