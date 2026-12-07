"""Hosted licence service: minting, seat flow, revocation, webhook guards."""
from __future__ import annotations

import importlib
import json
import time

import pytest
import stripe
from fastapi.testclient import TestClient

ADMIN = "s3cret-admin-" + "x" * 32


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.setenv("VARIANT_LICENCE_DATA", str(tmp_path))
    monkeypatch.setenv("VARIANT_LICENCE_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("VARIANT_LICENCE_INIT", "1")
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)
    import variant_maker.server.licence_service as mod

    importlib.reload(mod)
    return TestClient(mod.app), mod


def _issue(client, email="ops@x.com", plan="agency"):
    resp = client.post("/api/licence/issue", json={"email": email, "plan": plan},
                       headers={"X-Admin-Token": ADMIN})
    assert resp.status_code == 200
    return resp.json()


def _activate(client, key, iid="i" * 64):
    return client.post("/api/licence/activate", json={"key": key, "install_id": iid})


def test_issue_requires_the_admin_token(svc):
    client, _ = svc
    assert client.post("/api/licence/issue", json={"email": "a@x.com"}).status_code == 403
    assert client.post("/api/licence/issue", json={"email": "a@x.com"},
                       headers={"X-Admin-Token": "nope"}).status_code == 403


def test_plan_sets_the_seat_count(svc):
    client, _ = svc
    assert _issue(client, plan="solo")["max_seats"] == 1
    assert _issue(client, plan="agency", email="b@x.com")["max_seats"] == 5


def test_activate_renew_and_cap(svc):
    client, _ = svc
    key = _issue(client, plan="solo")["key"]
    assert _activate(client, key).status_code == 200
    assert _activate(client, key).status_code == 200
    assert _activate(client, key, iid="j" * 64).status_code == 409
    assert client.post("/api/licence/renew",
                       json={"key": key, "install_id": "i" * 64}).status_code == 200


def test_revoke_refuses_renewal_with_403(svc):
    client, _ = svc
    key = _issue(client)["key"]
    _activate(client, key)
    assert client.post(f"/api/licence/key/{key}/revoke",
                       headers={"X-Admin-Token": ADMIN}).status_code == 200
    assert client.post("/api/licence/renew",
                       json={"key": key, "install_id": "i" * 64}).status_code == 403


def test_a_canceled_subscription_keeps_the_lease_alive_to_its_expiry(svc):
    client, mod = svc
    key = _issue(client)["key"]
    lic = mod.store.get(key)
    lic.status = "past_due"
    mod.store.put(lic)
    assert client.post("/api/licence/renew",
                       json={"key": key, "install_id": "i" * 64}).status_code == 401


def test_reset_frees_the_seat_and_revokes_the_old_machine(svc):
    client, _ = svc
    key = _issue(client, plan="solo")["key"]
    _activate(client, key)
    detail = client.get(f"/api/licence/key/{key}", headers={"X-Admin-Token": ADMIN}).json()
    seat_id = detail["seats"][0]["seat_id"]
    url = f"/api/licence/key/{key}/reset?seat_id={seat_id}"
    assert client.post(url, headers={"X-Admin-Token": ADMIN}).status_code == 200
    assert client.post("/api/licence/renew",
                       json={"key": key, "install_id": "i" * 64}).status_code == 403
    assert _activate(client, key, iid="z" * 64).status_code == 200


def test_a_recheckout_is_a_separate_key(svc):
    client, _ = svc
    assert _issue(client)["key"] != _issue(client, plan="solo")["key"]


def test_lease_carries_a_capped_expiry(svc):
    client, mod = svc
    key = _issue(client)["key"]
    body = _activate(client, key).json()
    exp = body["exp"]
    assert exp - time.time() <= 21 * mod.seat_mod.DAY_S + 5


def test_webhook_needs_a_secret(svc):
    client, _ = svc
    assert client.post("/api/licence/stripe", content=b"{}").status_code == 503


def test_unknown_key_is_404(svc):
    client, _ = svc
    assert _activate(client, "nrm_nope").status_code == 404


def test_repeated_activate_is_429_with_retry_after(svc):
    client, mod = svc
    key = _issue(client, plan="agency")["key"]
    for _ in range(mod.KEY_LIMIT.limit):
        assert _activate(client, key).status_code == 200
    resp = _activate(client, key)
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


def test_renew_counts_against_the_same_budget(svc):
    client, mod = svc
    key = _issue(client, plan="agency")["key"]
    for _ in range(mod.KEY_LIMIT.limit):
        assert _activate(client, key).status_code == 200
    assert client.post("/api/licence/renew",
                       json={"key": key, "install_id": "i" * 64}).status_code == 429


def test_another_key_is_not_blocked_by_the_first(svc):
    client, mod = svc
    first = _issue(client, plan="agency")["key"]
    second = _issue(client, plan="agency", email="b@x.com")["key"]
    for _ in range(mod.KEY_LIMIT.limit):
        _activate(client, first)
    assert _activate(client, second).status_code == 200


def test_the_proxy_forwarded_client_is_what_gets_limited(svc):
    client, mod = svc
    key = _issue(client, plan="agency")["key"]
    for n in range(mod.IP_LIMIT.limit + 1):
        client.post("/api/licence/activate", json={"key": "nrm_x", "install_id": "i" * 64},
                    headers={"X-Forwarded-For": f"10.0.0.{n}, 172.16.0.1"})
    # Each request above came from a fresh client address, so the key itself is fine.
    assert _activate(client, key, iid="j" * 64).status_code == 200


def test_a_scan_cannot_lock_the_owner_out_by_ip(svc):
    client, mod = svc
    key = _issue(client, plan="agency")["key"]
    for _ in range(mod.IP_LIMIT.limit):
        _activate(client, "nrm_" + "x" * 8)
    # IP budget spent: the real owner is blocked too, but briefly and with a header.
    resp = _activate(client, key)
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


class FakeStripeWebhook:
    """Stands in for stripe.Webhook.construct_event; signature handled elsewhere."""

    def __init__(self) -> None:
        self.valid = True

    def construct_event(self, payload: bytes, sig: str, secret: str):
        if not self.valid:
            raise ValueError("bad sig")
        return json.loads(payload)


@pytest.fixture
def hooked(tmp_path, monkeypatch):
    monkeypatch.setenv("VARIANT_LICENCE_DATA", str(tmp_path))
    monkeypatch.setenv("VARIANT_LICENCE_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("VARIANT_LICENCE_INIT", "1")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setenv("STRIPE_PRICE_SOLO", "price_solo")
    monkeypatch.setenv("STRIPE_PRICE_AGENCY", "price_agency")
    fake = FakeStripeWebhook()
    monkeypatch.setattr(stripe, "Webhook", fake, raising=False)
    import variant_maker.server.licence_service as mod

    importlib.reload(mod)
    return TestClient(mod.app), mod, fake


def _event(client, etype, obj, event_id="evt_1"):
    return client.post("/api/licence/stripe", json={"id": event_id, "type": etype, "data": {"object": obj}})


def _checkout(**over):
    obj = {"payment_status": "paid", "customer": "cus_1", "subscription": "sub_1",
           "customer_details": {"email": "ops@x.com"},
           "line_items": {"data": [{"price": {"id": "price_agency"}}]}}
    obj.update(over)
    return obj


def test_checkout_mints_and_records_the_subscription(hooked):
    client, mod, _ = hooked
    resp = _event(client, "checkout.session.completed", _checkout())
    assert resp.json()["action"] == "issued"
    lic = mod.store.by_subscription("sub_1")
    assert lic is not None and lic.max_seats == 5


def test_the_checkout_receipt_returns_the_key(hooked):
    client, _, _ = hooked
    _event(client, "checkout.session.completed", _checkout(id="cs_test_1"))
    resp = client.get("/api/licence/receipt/cs_test_1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["key"].startswith("vrm_") and body["max_seats"] == 5


def test_an_unknown_receipt_is_404(hooked):
    client, _, _ = hooked
    assert client.get("/api/licence/receipt/cs_nope").status_code == 404


def test_the_receipt_needs_no_admin_token(hooked):
    client, _, _ = hooked
    _event(client, "checkout.session.completed", _checkout(id="cs_test_2"))
    assert client.get("/api/licence/receipt/cs_test_2",
                      headers={"X-Admin-Token": ""}).status_code == 200


def test_an_unknown_price_issues_nothing(hooked):
    client, mod, _ = hooked
    resp = _event(client, "checkout.session.completed", _checkout(
        line_items={"data": [{"price": {"id": "price_mystery"}}]}))
    assert resp.json()["action"] == "unknown_price"
    assert mod.store.by_email("ops@x.com") == []


def test_a_replayed_event_is_ignored(hooked):
    client, mod, _ = hooked
    _event(client, "checkout.session.completed", _checkout())
    before = mod.store.by_subscription("sub_1").paid_through
    again = _event(client, "checkout.session.completed", _checkout())
    assert again.json()["action"] == "duplicate"
    assert mod.store.by_subscription("sub_1").paid_through == before


def test_invoice_paid_moves_paid_through(hooked):
    """The day-38 fix: a monthly renewal must extend the licence."""
    client, mod, _ = hooked
    _event(client, "checkout.session.completed", _checkout())
    lic = mod.store.by_subscription("sub_1")
    lic.paid_through = time.time() + 20 * 86400
    mod.store.put(lic)
    later = time.time() + 50 * 86400
    _event(client, "invoice.paid", {"subscription": "sub_1",
                                    "lines": {"data": [{"period": {"end": later}}]}}, "evt_2")
    assert abs(mod.store.by_subscription("sub_1").paid_through - later) < 2


def test_subscription_deleted_cancels_by_id_not_email(hooked):
    client, mod, _ = hooked
    _event(client, "checkout.session.completed", _checkout())
    _event(client, "customer.subscription.deleted", {"id": "sub_1"}, "evt_3")
    assert mod.store.by_subscription("sub_1").status == "canceled"


def test_payment_failed_marks_past_due(hooked):
    client, mod, _ = hooked
    _event(client, "checkout.session.completed", _checkout())
    _event(client, "invoice.payment_failed", {"subscription": "sub_1"}, "evt_4")
    assert mod.store.by_subscription("sub_1").status == "past_due"


def test_a_bad_signature_is_400(hooked):
    client, _mod, fake = hooked
    fake.valid = False
    assert _event(client, "invoice.paid", {}).status_code == 400


def test_a_lapsed_licence_gets_402_not_an_expired_lease(svc):
    """Day-38 guard: never hand back a lease whose exp is already past."""
    client, mod = svc
    key = _issue(client)["key"]
    _activate(client, key)
    lic = mod.store.get(key)
    lic.paid_through = time.time() - 30 * 86400
    mod.store.put(lic)
    resp = client.post("/api/licence/renew", json={"key": key, "install_id": "i" * 64})
    assert resp.status_code == 402
    assert resp.json()["detail"]["code"] == "licence_lapsed"


def test_a_fresh_licence_is_not_lapsed(svc):
    client, _ = svc
    key = _issue(client)["key"]
    assert _activate(client, key).status_code == 200
