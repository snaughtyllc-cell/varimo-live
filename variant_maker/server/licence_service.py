"""Standalone licence service: the seat authority a shipped app talks to.

Runs separately from Studio so a Studio redeploy cannot take the licence
authority down with it. Keys are minted by the Stripe webhook, which means a
cancelled subscription refuses renewal and the lease runs out on its own.

Mount it under a host that already terminates TLS (Railway, Fly, Caddy):

    VARIANT_LICENCE_ADMIN_TOKEN=...  mint/revoke/issue keys
    STRIPE_WEBHOOK_SECRET=...        checkout and subscription webhooks
    VARIANT_LICENCE_DATA=/data       licence JSON and the signing key
    VARIANT_LICENCE_PUBLIC_URL=https://licence.example

Run: ``uvicorn variant_maker.server.licence_service:app``.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from variant_maker.server import licence as seat_mod
from variant_maker.server.billing import session_email
from variant_maker.server.ratelimit import SlidingWindow
from variant_maker.server.licence import (
    Clock,
    Licence,
    LicenceStore,
    SeatFull,
    activate,
    lapsed,
    lease_expiry,
    load_private_key,
    public_key_b64,
    reset_seat,
    sign_lease,
)

KEY_ID = "k1"
# Activate/renew carry no session, so a leaked key could fill its seats from a
# script and burn the owner's five resets. Two windows: one key cannot be
# hammered, and one IP scanning thousands of keys cannot lock out an owner.
KEY_LIMIT = SlidingWindow(10, 60)
IP_LIMIT = SlidingWindow(60, 60)
# Matches the tiers doc: Solo is one machine, Agency is five.
MAX_SEATS = {"solo": 1, "creator": 1, "studio": 3, "agency": 5}
# A month of paid time is the most a lease may be issued for at once.
MAX_PERIOD_S = 40 * seat_mod.DAY_S

DATA = os.environ.get("VARIANT_LICENCE_DATA", "./licence-data")
ADMIN_TOKEN = os.environ.get("VARIANT_LICENCE_ADMIN_TOKEN", "").strip()
if ADMIN_TOKEN and len(ADMIN_TOKEN) < 32:
    # A hand-typed short token is the realistic guessable case, not 256-bit keys.
    raise RuntimeError("VARIANT_LICENCE_ADMIN_TOKEN must be at least 32 characters")
WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()

store = LicenceStore(f"{DATA}/licences.json")
# Fail boot rather than minting a new key: a fresh key silently invalidates
# every lease already in the wild. Generate one once with VARIANT_LICENCE_INIT=1.
private_key = load_private_key(
    f"{DATA}/lease-key.pem", create=os.environ.get("VARIANT_LICENCE_INIT") == "1",
)
KEY_FINGERPRINT = hashlib.sha256(public_key_b64(private_key).encode()).hexdigest()[:16]
clock = Clock(f"{DATA}/clock.json")

app = FastAPI(title="Varimo licence service")


class ActivateIn(BaseModel):
    key: str = ""
    install_id: str = ""
    device_name: str = ""
    app_version: str = ""
    os_version: str = ""


class IssueIn(BaseModel):
    email: str
    plan: str = "agency"
    paid_through: float | None = None


def _admin(token: str = Header(default="", alias="X-Admin-Token")) -> None:
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="admin token not configured")
    if not secrets.compare_digest(token.encode(), ADMIN_TOKEN.encode()):
        raise HTTPException(status_code=403, detail="admin only")


def _lease(lic: Licence, seat, now: float) -> dict[str, Any]:
    claims = {
        "v": seat_mod.LEASE_VERSION,
        "kid": KEY_ID,
        "licence_id": lic.key,
        "seat_id": seat.seat_id,
        "install_id": seat.install_id,
        "plan": lic.plan,
        "iat": int(now),
        "exp": int(lease_expiry(lic, now=now)),
    }
    return {"lease": sign_lease(claims, private_key), "exp": claims["exp"], "plan": lic.plan}


def _issued(lic: Licence, seat, now: float) -> dict[str, Any]:
    """Never sign a lease that is already dead: a lapsed licence keeps its old one."""
    if lapsed(lic, now):
        raise HTTPException(
            status_code=402,
            detail={"code": "licence_lapsed", "message": "subscription lapsed"},
        )
    return _lease(lic, seat, now)


def _usable(lic: Licence) -> None:
    """401 keeps the cached lease; only an explicit revoke is a 403."""
    if lic.status not in ("active", "trialing"):
        raise HTTPException(
            status_code=401, detail={"code": "licence_inactive", "message": lic.status},
        )


def issue_key(*, email: str, plan: str, paid_through: float,
              subscription_id: str = "") -> Licence:
    """One licence per subscription. A new check-out is a new subscription, so it
    gets its own key instead of overwriting somebody else's seat count."""
    kind = plan if plan in MAX_SEATS else "agency"
    if subscription_id:
        lic = store.by_subscription(subscription_id)
        if lic is not None:
            lic.paid_through = max(lic.paid_through, paid_through)
            lic.status = "active"
            return store.put(lic)
    return store.issue(
        plan=kind, max_seats=MAX_SEATS[kind], email=email,
        paid_through=paid_through,
    )


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": "1", "key": KEY_FINGERPRINT, "licences": store.count()}


@app.get("/api/licence/pubkey")
def pubkey() -> dict[str, str]:
    return {"kid": KEY_ID, "key": public_key_b64(private_key)}


def _client_ip(request: Request) -> str:
    """Real client behind the TLS proxy; the leftmost entry is the origin."""
    forwarded = request.headers.get("x-forwarded-for", "")
    first = forwarded.split(",")[0].strip()
    if first:
        return first
    return request.client.host if request.client else "unknown"


def _throttle(request: Request, key: str) -> None:
    waits = [IP_LIMIT.hit(_client_ip(request))]
    if key:
        waits.append(KEY_LIMIT.hit(key))
    blocked = [w for w in waits if w is not None]
    if blocked:
        wait = max(blocked)
        raise HTTPException(
            status_code=429, detail="too many attempts",
            headers={"Retry-After": str(max(1, round(wait)))},
        )


@app.post("/api/licence/activate")
def activate_route(body: ActivateIn, request: Request) -> dict[str, Any]:
    now = time.time()
    _throttle(request, body.key.strip())
    clock.bump(now)
    lic = store.get(body.key)
    if lic is None:
        raise HTTPException(status_code=404, detail="unknown licence key")
    _usable(lic)
    iid = body.install_id.strip()
    if not iid or len(iid) > 128:
        raise HTTPException(status_code=400, detail="install_id required")
    try:
        seat = activate(
            lic, iid=iid, device_name=body.device_name[:64],
            app_version=body.app_version[:32], os_version=body.os_version[:32],
        )
    except SeatFull as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    store.put(lic)
    return _issued(lic, seat, now)


@app.post("/api/licence/renew")
def renew_route(body: ActivateIn, request: Request) -> dict[str, Any]:
    now = time.time()
    _throttle(request, body.key.strip())
    clock.bump(now)
    lic = store.get(body.key)
    if lic is None:
        raise HTTPException(status_code=401, detail="unknown licence key")
    # A revoked seat is a 403 even when the whole licence was cancelled, so the
    # app drops the lease instead of sitting in a 401 grace loop.
    revoked = any(s.install_id == body.install_id.strip() and s.revoked for s in lic.seats)
    seat = lic.live_seat(body.install_id.strip())
    if seat is None:
        if revoked:
            raise HTTPException(
                status_code=403, detail={"code": "seat_revoked", "message": "seat was reset"},
            )
        _usable(lic)
        raise HTTPException(status_code=409, detail="not activated on this machine")
    _usable(lic)
    seat.last_seen_utc = seat_mod._now_utc()
    if body.app_version:
        seat.app_version = body.app_version[:32]
    store.put(lic)
    return _issued(lic, seat, now)


@app.post("/api/licence/issue", dependencies=[Depends(_admin)])
def issue(body: IssueIn) -> dict[str, Any]:
    paid_through = body.paid_through or (time.time() + 31 * seat_mod.DAY_S)
    if paid_through - time.time() > MAX_PERIOD_S:
        paid_through = time.time() + MAX_PERIOD_S
    lic = issue_key(email=body.email, plan=body.plan, paid_through=paid_through)
    return {"key": lic.key, "plan": lic.plan, "max_seats": lic.max_seats,
            "paid_through": lic.paid_through}


@app.get("/api/licence/receipt/{session_id}")
def receipt(session_id: str) -> dict[str, Any]:
    """Show the buyer their key from the unguessable Stripe receipt.

    Deliberately returns the key itself: the session id is the secret, and the
    buyer has no account at this point. Lookup is by session, never by email,
    so knowing somebody's address does not reveal their key.
    """
    lic = store.by_session(session_id)
    if lic is None:
        raise HTTPException(status_code=404, detail="checkout session not found")
    return {"key": lic.key, "plan": lic.plan, "max_seats": lic.max_seats}


@app.get("/api/licence/key/{licence_id}", dependencies=[Depends(_admin)])
def key_detail(licence_id: str) -> dict[str, Any]:
    lic = store.get(licence_id)
    if lic is None:
        raise HTTPException(status_code=404, detail="unknown licence key")
    return {
        "key": lic.key, "plan": lic.plan, "max_seats": lic.max_seats,
        "status": lic.status, "paid_through": lic.paid_through,
        "seats": [
            {"seat_id": s.seat_id, "device_name": s.device_name,
             "last_seen_utc": s.last_seen_utc, "revoked": s.revoked}
            for s in lic.seats
        ],
    }


@app.post("/api/licence/key/{licence_id}/revoke", dependencies=[Depends(_admin)])
def revoke(licence_id: str) -> dict[str, Any]:
    lic = store.get(licence_id)
    if lic is None:
        raise HTTPException(status_code=404, detail="unknown licence key")
    lic.status = "canceled"
    for seat in lic.seats:
        seat.revoked = True
    store.put(lic)
    return {"revoked": True, "key": lic.key}


@app.post("/api/licence/key/{licence_id}/reset", dependencies=[Depends(_admin)])
def reset(licence_id: str, seat_id: str) -> dict[str, Any]:
    lic = store.get(licence_id)
    if lic is None:
        raise HTTPException(status_code=404, detail="unknown licence key")
    try:
        seat = reset_seat(lic, seat_id)
    except SeatFull as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    if seat is None:
        raise HTTPException(status_code=404, detail="seat not found")
    store.put(lic)
    return {"reset": True, "seat_id": seat_id}


def _stripe_event(payload: bytes, sig: str) -> dict[str, Any]:
    if not WEBHOOK_SECRET:
        raise HTTPException(status_code=503, detail="webhook secret not set")
    try:
        import stripe
    except ImportError as exc:  # pragma: no cover - dependency is in [server]
        raise HTTPException(status_code=503, detail="stripe sdk missing") from exc
    try:
        stripe.Webhook.construct_event(payload, sig, WEBHOOK_SECRET)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="invalid signature") from exc
    return json.loads(payload)


def _plan_for(session: dict[str, Any]) -> str | None:
    """Price ID decides the tier; metadata is only a fallback."""
    prices = {
        v.strip(): k for k, v in {
            "solo": os.environ.get("STRIPE_PRICE_SOLO", ""),
            "creator": os.environ.get("STRIPE_PRICE_CREATOR", ""),
            "studio": os.environ.get("STRIPE_PRICE_STUDIO", ""),
            "agency": os.environ.get("STRIPE_PRICE_AGENCY", ""),
        }.items() if v.strip()
    }
    items = (session.get("line_items") or {}).get("data") or []
    for item in items:
        price = (item.get("price") or {}).get("id") if isinstance(item, dict) else None
        if isinstance(price, str):
            # An unknown price is a misconfiguration, not a free agency key.
            return prices.get(price)
    meta_plan = str((session.get("metadata") or {}).get("plan") or "").strip().lower()
    return meta_plan or None


def _period_end(obj: dict[str, Any]) -> float | None:
    """Line period end. An invoice's own period is absent; the lines carry it."""
    lines = (obj.get("lines") or {}).get("data") or []
    for item in [obj, *lines]:
        period = item.get("period") if isinstance(item, dict) else None
        if isinstance(period, dict) and isinstance(period.get("end"), (int, float)):
            return float(period["end"])
    return None


@app.post("/api/licence/stripe")
async def stripe_webhook(request: Request) -> JSONResponse:
    event = _stripe_event(await request.body(), request.headers.get("stripe-signature") or "")
    if store.seen_event(str(event.get("id") or "")):
        return JSONResponse({"received": True, "action": "duplicate"})
    etype = str(event.get("type") or "")
    payload = (event.get("data") or {}).get("object") or {}
    if not isinstance(payload, dict):
        return JSONResponse({"received": True, "action": "ignored"})

    if etype in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
        if payload.get("payment_status") not in ("paid", "no_payment_required"):
            return JSONResponse({"received": True, "action": "unpaid"})
        email = session_email(payload)
        if not email:
            return JSONResponse({"received": True, "action": "no_email"})
        plan = _plan_for(payload)
        if plan is None:
            return JSONResponse({"received": True, "action": "unknown_price"})
        lic = issue_key(
            email=email, plan=plan, paid_through=time.time() + 31 * seat_mod.DAY_S,
            subscription_id=str(payload.get("subscription") or ""),
        )
        lic.stripe_customer_id = str(payload.get("customer") or lic.stripe_customer_id)
        lic.stripe_subscription_id = str(
            payload.get("subscription") or lic.stripe_subscription_id
        )
        lic.stripe_session_id = str(payload.get("id") or lic.stripe_session_id)
        store.put(lic)
        return JSONResponse({"received": True, "action": "issued"})

    if etype == "invoice.paid":
        # Monthly renewals never create a checkout session; this is what keeps
        # paid_through moving. Without it every buyer lapses around day 38.
        sub = payload.get("subscription")
        lic = store.by_subscription(str(sub or ""))
        end = _period_end(payload)
        if lic is None or end is None:
            return JSONResponse({"received": True, "action": "ignored"})
        lic.paid_through = max(lic.paid_through, end)
        lic.status = "active"
        store.put(lic)
        return JSONResponse({"received": True, "action": "extended"})

    if etype == "invoice.payment_failed":
        lic = store.by_subscription(str(payload.get("subscription") or ""))
        if lic is None:
            return JSONResponse({"received": True, "action": "ignored"})
        lic.status = "past_due"
        store.put(lic)
        return JSONResponse({"received": True, "action": "past_due"})

    if etype in {"customer.subscription.deleted", "customer.subscription.paused"}:
        sub = str(payload.get("id") or "")
        lic = store.by_subscription(sub)
        if lic is None:
            return JSONResponse({"received": True, "action": "ignored"})
        lic.status = "canceled"
        store.put(lic)
        return JSONResponse({"received": True, "action": "canceled"})

    return JSONResponse({"received": True, "action": "ignored"})


@app.get("/api/licence/verify")
def verify(key: str) -> dict[str, Any]:
    """Kept separate from activate so a status page never burns a seat."""
    lic = store.get(key)
    if lic is None:
        raise HTTPException(status_code=404, detail="unknown licence key")
    return {"plan": lic.plan, "status": lic.status,
            "used": sum(1 for s in lic.seats if not s.revoked), "max": lic.max_seats}


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
