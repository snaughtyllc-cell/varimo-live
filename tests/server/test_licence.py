"""Seat licensing: binding, idempotency, caps, resets, leases."""
from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from variant_maker.server import licence as lic_mod
from variant_maker.server.licence import (
    Clock,
    LicenceStore,
    SeatFull,
    activate,
    install_id,
    lease_expiry,
    reset_seat,
    sign_lease,
    verify_lease,
)

KEY = Ed25519PrivateKey.generate()


@pytest.fixture
def store(tmp_path):
    return LicenceStore(str(tmp_path / "licences.json"))


@pytest.fixture
def licence(store):
    return store.issue(plan="agency", max_seats=2, email="a@x.com", paid_through=2e9)


def test_install_id_is_stable_and_case_insensitive():
    assert install_id("ABC-123") == install_id(" abc-123 ")
    assert install_id("abc") != install_id("abd")


def test_activate_binds_once_and_refreshes(licence):
    first = activate(licence, iid="i1", device_name="Mac A", now=1000)
    again = activate(licence, iid="i1", device_name="Mac A2", now=2000)
    assert first.seat_id == again.seat_id
    assert len(licence.seats) == 1
    assert again.last_seen_utc != first.activated_utc
    assert again.device_name == "Mac A2"


def test_seat_cap_blocks_a_new_machine(licence):
    activate(licence, iid="i1")
    activate(licence, iid="i2")
    with pytest.raises(SeatFull):
        activate(licence, iid="i3")


def test_reset_frees_a_seat_and_allows_a_new_machine(licence):
    seat = activate(licence, iid="i1")
    activate(licence, iid="i2")
    reset_seat(licence, seat.seat_id, now=1000)
    assert licence.live_seat("i1") is None
    activate(licence, iid="i3")
    with pytest.raises(SeatFull):
        activate(licence, iid="i4")


def test_reset_rate_limit(licence):
    for n in range(lic_mod.RESET_LIMIT):
        seat = activate(licence, iid=f"i{n}")
        reset_seat(licence, seat.seat_id, now=1000 + n)
    seat = activate(licence, iid="last")
    with pytest.raises(SeatFull):
        reset_seat(licence, seat.seat_id, now=2000)


def test_reset_window_expires(licence):
    for n in range(lic_mod.RESET_LIMIT):
        seat = activate(licence, iid=f"i{n}")
        reset_seat(licence, seat.seat_id, now=1000)
    seat = activate(licence, iid="last")
    later = 1000 + lic_mod.RESET_WINDOW_S + 1
    assert reset_seat(licence, seat.seat_id, now=later) is not None


def test_lease_is_capped_by_paid_through(licence):
    licence.paid_through = 10_000
    exp = lease_expiry(licence, now=0)
    assert exp == 10_000 + lic_mod.PAID_GRACE_DAYS * lic_mod.DAY_S


def test_lease_without_paid_through_fails_closed_to_the_grace(licence):
    # 0 is "never set", not unlimited: never sign a lease past a week of grace.
    licence.paid_through = 0
    assert lease_expiry(licence, now=0) == lic_mod.PAID_GRACE_DAYS * lic_mod.DAY_S


def test_lease_round_trips_and_rejects_tampering():
    claims = {
        "v": 1, "kid": "k1", "licence_id": "l1", "seat_id": "s1",
        "install_id": "i1", "plan": "agency", "exp": 999,
    }
    token = sign_lease(claims, KEY)
    assert verify_lease(token, KEY.public_key()) == claims

    _body, _sig = token.split(".")
    forged_body, forged_sig = sign_lease({**claims, "plan": "internal"}, KEY).split(".")
    assert verify_lease(f"{forged_body}.{forged_sig}", KEY.public_key())["plan"] == "internal"
    assert verify_lease(f"{forged_body}.{_sig}", KEY.public_key()) is None
    assert verify_lease("nope", KEY.public_key()) is None


def test_lease_rejects_a_different_key():
    token = sign_lease(
        {"v": 1, "licence_id": "l", "seat_id": "s", "install_id": "i", "plan": "p", "exp": 1},
        Ed25519PrivateKey.generate(),
    )
    assert verify_lease(token, KEY.public_key()) is None


def test_clock_flags_a_rollback(tmp_path):
    clock = Clock(str(tmp_path / "clock.json"))
    clock.bump(10_000)
    assert not clock.rolled_back(9_999)
    assert clock.rolled_back(10_000 - lic_mod.CLOCK_ROLLBACK_S - 1)


def test_store_round_trips_seats(store):
    issued = store.issue(plan="solo", max_seats=1, email="b@x.com")
    activate(issued, iid="i1", device_name="Mac")
    store.put(issued)
    again = store.get(issued.key)
    assert again is not None
    assert again.seats[0].device_name == "Mac"
    assert again.seats[0].install_id == "i1"
    assert [lic.key for lic in store.by_email("B@X.com")] == [issued.key]
