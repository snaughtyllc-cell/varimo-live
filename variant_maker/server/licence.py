"""Seat licensing: one licence, N machines, each bound to a hardware id.

The lease is an Ed25519-signed blob the desktop app verifies offline. A copied
``.app`` or a copied support folder carries the lease but not the hardware, so
the app recomputes the install id at every launch and compares it to the claim.

This stops casual sharing. It does not stop someone reading the Python.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

INSTALL_SALT = "varimo-install-v1:"
LEASE_VERSION = 1
DAY_S = 86_400

# 21 days offline, still capped by paid-through + 7. Long enough for a trip,
# short enough that a cancelled card is noticed inside a billing cycle.
LEASE_DAYS = 21
PAID_GRACE_DAYS = 7
CLOCK_ROLLBACK_S = DAY_S


def install_id(raw_uuid: str) -> str:
    """Stable install id. No secret is implied; the salt only labels the version."""
    return hashlib.sha256((INSTALL_SALT + raw_uuid.strip().lower()).encode()).hexdigest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass
class Seat:
    install_id: str
    seat_id: str
    device_name: str = ""
    app_version: str = ""
    os_version: str = ""
    activated_utc: str = ""
    last_seen_utc: str = ""
    revoked: bool = False


@dataclass
class Licence:
    """One paid key. ``max_seats`` comes from the plan, never from the client."""

    key: str
    plan: str
    max_seats: int
    email: str = ""
    workspace_id: str = ""
    paid_through: float = 0.0
    status: str = "active"
    seats: list[Seat] = field(default_factory=list)
    created_utc: str = ""
    reset_window: list[float] = field(default_factory=list)
    # Set from Stripe. Cancel is keyed on the subscription, never on email:
    # a Subscription object carries no email at all.
    stripe_customer_id: str = ""
    stripe_subscription_id: str = ""
    # The checkout receipt the buyer lands back on; the only way to show them
    # the key before they have any account.
    stripe_session_id: str = ""

    def live_seat(self, iid: str) -> Seat | None:
        for seat in self.seats:
            if seat.install_id == iid and not seat.revoked:
                return seat
        return None


def _now_utc() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class LicenceStore:
    """Licences on the data volume, keyed by the key itself.

    A key is a bearer secret, so it is only ever shown to the buyer. Storing it
    as the map key keeps seat lookup one dict hit.
    """

    def __init__(self, path: str) -> None:
        self._path = path
        # One process, one lock: every request re-reads and rewrites this file,
        # so two overlapping writes could otherwise drop a licence.
        self._lock = threading.RLock()

    def _load(self) -> dict:
        if not os.path.isfile(self._path):
            return {"licences": {}, "events": []}
        try:
            with open(self._path, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, ValueError) as exc:
            # Fail loudly: returning empty here makes the next write erase the store.
            raise ValueError(f"unreadable licence store {self._path}: {exc}") from exc
        if not isinstance(raw, dict):
            return {"licences": {}}
        rows = raw.get("licences")
        events = raw.get("events")
        return {"licences": rows if isinstance(rows, dict) else {},
                "events": events if isinstance(events, list) else []}

    def _save(self, data: dict) -> None:
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self._path) or ".",
                                   prefix=".licences-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def _parse(raw: object, key: str = "") -> Licence | None:
        if not isinstance(raw, dict):
            return None
        seats = []
        for s in raw.get("seats") or []:
            if isinstance(s, dict) and s.get("install_id"):
                seats.append(Seat(
                    install_id=str(s["install_id"]),
                    seat_id=str(s.get("seat_id") or ""),
                    device_name=str(s.get("device_name") or ""),
                    app_version=str(s.get("app_version") or ""),
                    os_version=str(s.get("os_version") or ""),
                    activated_utc=str(s.get("activated_utc") or ""),
                    last_seen_utc=str(s.get("last_seen_utc") or ""),
                    revoked=bool(s.get("revoked")),
                ))
        return Licence(
            key=str(raw.get("key") or key),
            plan=str(raw.get("plan") or "agency"),
            max_seats=int(raw.get("max_seats") or 0),
            email=str(raw.get("email") or ""),
            workspace_id=str(raw.get("workspace_id") or ""),
            paid_through=float(raw.get("paid_through") or 0),
            status=str(raw.get("status") or "active"),
            seats=seats,
            created_utc=str(raw.get("created_utc") or ""),
            reset_window=[float(x) for x in raw.get("reset_window") or []],
            stripe_customer_id=str(raw.get("stripe_customer_id") or ""),
            stripe_subscription_id=str(raw.get("stripe_subscription_id") or ""),
            stripe_session_id=str(raw.get("stripe_session_id") or ""),
        )

    def get(self, key: str) -> Licence | None:
        with self._lock:
            raw = self._load()["licences"].get(key.strip())
        return self._parse(raw, key)

    def by_email(self, email: str) -> list[Licence]:
        addr = email.strip().lower()
        with self._lock:
            rows = list(self._load()["licences"].items())
        return [lic for lic in (self._parse(raw, k) for k, raw in rows)
                if lic is not None and lic.email == addr]

    def by_subscription(self, subscription_id: str) -> Licence | None:
        sub = subscription_id.strip()
        if not sub:
            return None
        with self._lock:
            rows = list(self._load()["licences"].items())
        for key, raw in rows:
            lic = self._parse(raw, key)
            if lic is not None and lic.stripe_subscription_id == sub:
                return lic
        return None

    def by_session(self, session_id: str) -> Licence | None:
        sid = session_id.strip()
        if not sid:
            return None
        with self._lock:
            rows = list(self._load()["licences"].items())
        for key, raw in rows:
            lic = self._parse(raw, key)
            if lic is not None and lic.stripe_session_id == sid:
                return lic
        return None

    def count(self) -> int:
        with self._lock:
            return len(self._load()["licences"])

    def put(self, lic: Licence) -> Licence:
        with self._lock:
            data = self._load()
            data["licences"][lic.key] = asdict(lic)
            self._save(data)
        return lic

    def seen_event(self, event_id: str) -> bool:
        """Record a Stripe event id. False means it was already handled."""
        if not event_id:
            return False
        with self._lock:
            data = self._load()
            if event_id in data["events"]:
                return True
            data["events"] = (data["events"] + [event_id])[-500:]
            self._save(data)
            return False

    def issue(self, *, plan: str, max_seats: int, email: str = "",
              workspace_id: str = "", paid_through: float = 0.0) -> Licence:
        lic = Licence(
            key="vrm_" + secrets.token_urlsafe(24),
            plan=plan,
            max_seats=max_seats,
            email=email.strip().lower(),
            workspace_id=workspace_id,
            paid_through=paid_through,
            created_utc=_now_utc(),
        )
        return self.put(lic)


class SeatFull(Exception):
    """All seats are taken and none of them is this machine."""


def activate(
    lic: Licence,
    *,
    iid: str,
    device_name: str = "",
    app_version: str = "",
    os_version: str = "",
    now: float | None = None,
) -> Seat:
    """Bind this machine to a seat. Idempotent: a repeat call refreshes, never doubles."""
    ts = time.time() if now is None else now
    stamp = _dt.datetime.fromtimestamp(ts, _dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    live = lic.live_seat(iid)
    if live is not None:
        live.last_seen_utc = stamp
        if device_name:
            live.device_name = device_name
        if app_version:
            live.app_version = app_version
        if os_version:
            live.os_version = os_version
        return live
    if sum(1 for s in lic.seats if not s.revoked) >= lic.max_seats:
        raise SeatFull(f"{lic.max_seats} seats are in use")
    seat = Seat(
        install_id=iid,
        seat_id="seat_" + secrets.token_hex(6),
        device_name=device_name,
        app_version=app_version,
        os_version=os_version,
        activated_utc=stamp,
        last_seen_utc=stamp,
    )
    lic.seats.append(seat)
    return seat


# Reset is the only way a seat moves. Cap the churn so a shared key cannot be
# used as a floating licence.
RESET_LIMIT = 5
RESET_WINDOW_S = 30 * DAY_S


def reset_seat(lic: Licence, seat_id: str, *, now: float | None = None) -> Seat | None:
    """Free one seat. The old machine's next renewal is refused with ``revoked``."""
    ts = time.time() if now is None else now
    recent = [t for t in lic.reset_window if ts - t < RESET_WINDOW_S]
    if len(recent) >= RESET_LIMIT:
        raise SeatFull(f"{RESET_LIMIT} resets in 30 days; contact support")
    seat = next((s for s in lic.seats if s.seat_id == seat_id and not s.revoked), None)
    if seat is None:
        return None
    seat.revoked = True
    lic.reset_window = recent + [ts]
    return seat


def lease_expiry(lic: Licence, *, now: float | None = None) -> float:
    """Never outlive the paid period by more than the grace."""
    ts = time.time() if now is None else now
    exp = ts + LEASE_DAYS * DAY_S
    # 0 means "never set", not "unlimited": a corrupted field must fail closed.
    cap = (lic.paid_through if lic.paid_through > 0 else ts) + PAID_GRACE_DAYS * DAY_S
    return min(exp, cap)


def lapsed(lic: Licence, now: float) -> bool:
    """True when even the grace is gone, so a fresh lease would be born expired."""
    return lic.paid_through > 0 and lic.paid_through + PAID_GRACE_DAYS * DAY_S <= now


def sign_lease(claims: dict, private_key: Ed25519PrivateKey) -> str:
    body = _b64(json.dumps(claims, separators=(",", ":"), sort_keys=True).encode())
    return body + "." + _b64(private_key.sign(body.encode()))


def verify_lease(token: str, public_key: Ed25519PublicKey) -> dict | None:
    """Signature and shape only. Expiry is the caller's job (it needs a clock)."""
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    body, sig = token.split(".")
    try:
        public_key.verify(_unb64(sig), body.encode())
        claims = json.loads(_unb64(body))
    except (InvalidSignature, ValueError, TypeError):
        return None
    if not isinstance(claims, dict) or claims.get("v") != LEASE_VERSION:
        return None
    for key in ("licence_id", "seat_id", "install_id", "plan"):
        if not isinstance(claims.get(key), str) or not claims[key]:
            return None
    if not isinstance(claims.get("exp"), (int, float)):
        return None
    return claims


def load_private_key(path: str, *, create: bool = True) -> Ed25519PrivateKey:
    """Read the signing key. ``create=False`` makes a missing explicit key an error
    instead of silently minting one, which is what made a stale key shadow the
    key the app was shipped with."""
    if os.path.isfile(path):
        with open(path, "rb") as f:
            return serialization.load_pem_private_key(f.read(), password=None)  # type: ignore[return-value]
    if not create:
        raise FileNotFoundError(f"no lease key at {path}")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    return key


def public_key_b64(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    return _b64(raw)


class Clock:
    """Lease checks with a high-water mark, so a rolled-back clock is caught."""

    def __init__(self, path: str) -> None:
        self._path = path

    def read(self) -> float:
        try:
            with open(self._path, encoding="utf-8") as f:
                return float(json.load(f).get("high_water") or 0)
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            return 0.0

    def bump(self, now: float) -> float:
        high = max(self.read(), now)
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump({"high_water": high}, f)
        return high

    def rolled_back(self, now: float) -> bool:
        return now < self.read() - CLOCK_ROLLBACK_S
