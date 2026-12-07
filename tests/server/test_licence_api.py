"""Licence routes: activation, renewal, revocation, owner-only seat reset."""
from __future__ import annotations

from fastapi.testclient import TestClient

from tests.server.fakes import FakeRunner
from tests.server.test_auth_app import ADMIN, _password_login
from variant_maker.server.app import create_app
from variant_maker.server.jobs import JobStore
from variant_maker.server.licence import LicenceStore
from variant_maker.server.workspace import Workspace


def _client(tmp_path):
    from variant_maker.server.tenants import ADMIN_EMAIL_ENV

    env = {ADMIN_EMAIL_ENV: ADMIN, "VARIANT_AUTH_SECRET": "s"}
    app = create_app(
        JobStore(Workspace(str(tmp_path)), FakeRunner({})),
        hydrate=False,
        auth_environ=env,
        oauth_environ=env,
        sa_json_path="",
        billing_environ=env,
    )
    return TestClient(app), str(tmp_path)


def _issue(tmp_path, seats=2):
    return LicenceStore(f"{tmp_path}/licences.json").issue(
        plan="agency", max_seats=seats, email=ADMIN.lower(), paid_through=2e9,
    )


def test_activate_then_renew_returns_a_verifiable_lease(tmp_path):
    client, root = _client(tmp_path)
    lic = _issue(root)
    body = {"key": lic.key, "install_id": "i" * 64, "device_name": "Mac A"}
    first = client.post("/api/licence/activate", json=body)
    assert first.status_code == 200
    assert first.json()["plan"] == "agency"
    again = client.post("/api/licence/activate", json=body)
    assert again.status_code == 200
    renewed = client.post("/api/licence/renew", json=body)
    assert renewed.status_code == 200


def test_activation_is_capped_and_409_when_full(tmp_path):
    client, root = _client(tmp_path)
    lic = _issue(root, seats=1)
    assert client.post("/api/licence/activate",
                       json={"key": lic.key, "install_id": "a"}).status_code == 200
    full = client.post("/api/licence/activate", json={"key": lic.key, "install_id": "b"})
    assert full.status_code == 409


def test_unknown_key_is_404_and_reset_seat_renews_403(tmp_path):
    client, root = _client(tmp_path)
    assert client.post("/api/licence/activate",
                       json={"key": "nope", "install_id": "a"}).status_code == 404

    lic = _issue(root, seats=1)
    client.post("/api/licence/activate", json={"key": lic.key, "install_id": "a"})
    seats = LicenceStore(f"{root}/licences.json").get(lic.key).seats
    seat_id = seats[0].seat_id

    jeff = TestClient(client.app)
    _password_login(jeff, ADMIN, "secret12")
    assert jeff.get("/api/licence/seats").status_code == 200
    jeff.post(f"/api/licence/seats/{seat_id}/reset")
    revoked = client.post("/api/licence/renew", json={"key": lic.key, "install_id": "a"})
    assert revoked.status_code == 403
    assert client.post("/api/licence/activate",
                       json={"key": lic.key, "install_id": "b"}).status_code == 200


def test_seat_list_requires_login(tmp_path):
    client, _root = _client(tmp_path)
    assert client.get("/api/licence/seats").status_code == 401


def test_pubkey_is_published(tmp_path):
    client, _root = _client(tmp_path)
    body = client.get("/api/licence/pubkey").json()
    assert body["kid"] and len(body["key"]) > 20
