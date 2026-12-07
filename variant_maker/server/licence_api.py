"""Activation and renewal for the desktop app, plus seat management for the owner.

``activate`` and ``renew`` are unauthenticated apart from the licence key: the
app has no account session before it is activated. ``seats`` and ``reset`` are
signed-in only, so a key alone cannot evict anybody.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from variant_maker.server import licence as seat_mod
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
from variant_maker.server.tenants import normalize_email

KEY_ID = "k1"


class ActivateIn(BaseModel):
    key: str = ""
    install_id: str = ""
    device_name: str = ""
    app_version: str = ""
    os_version: str = ""


def _lease(lic: Licence, seat, private_key, now: float) -> dict[str, Any]:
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


def _issued(lic: Licence, seat, private_key, now: float) -> dict[str, Any]:
    """Never sign a lease that is already dead: a lapsed licence keeps its old one."""
    if lapsed(lic, now):
        raise HTTPException(
            status_code=402,
            detail={"code": "licence_lapsed", "message": "subscription lapsed"},
        )
    return _lease(lic, seat, private_key, now)


def _usable(lic: Licence) -> None:
    # 401 = keep the cached lease and try later. Only 403 means "drop it".
    if lic.status not in ("active", "trialing"):
        raise HTTPException(
            status_code=401, detail={"code": "licence_inactive", "message": lic.status},
        )


def register_licence_routes(
    app: FastAPI,
    *,
    data_dir: str,
    require_user: Callable[[Request], Any],
    key_path: str | None = None,
) -> None:
    store = LicenceStore(f"{data_dir}/licences.json")
    # The bundled key ships beside the code; the data dir is only the fallback.
    private_key = load_private_key(key_path or f"{data_dir}/lease-key.pem",
                                   create=key_path is None)
    clock = Clock(f"{data_dir}/lease-clock.json")

    @app.get("/api/licence/pubkey")
    def pubkey() -> dict[str, str]:
        return {"kid": KEY_ID, "key": public_key_b64(private_key)}

    @app.post("/api/licence/activate")
    def activate_route(body: ActivateIn) -> dict[str, Any]:
        now = time.time()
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
        return _issued(lic, seat, private_key, now)

    @app.post("/api/licence/renew")
    def renew_route(body: ActivateIn) -> dict[str, Any]:
        now = time.time()
        clock.bump(now)
        lic = store.get(body.key)
        if lic is None:
            raise HTTPException(status_code=401, detail="unknown licence key")
        revoked = any(s.install_id == body.install_id.strip() and s.revoked for s in lic.seats)
        seat = lic.live_seat(body.install_id.strip())
        if seat is None:
            # revoked and unknown are different: revoked evicts, unknown re-activates.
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
        return _issued(lic, seat, private_key, now)

    @app.get("/api/licence/receipt/{session_id}")
    def receipt_route(session_id: str) -> dict[str, Any]:
        """Hand the buyer their key from the Stripe receipt, no account needed."""
        if remote:
            import httpx

            try:
                resp = httpx.get(f"{remote}/api/licence/receipt/{session_id}", timeout=8.0)
            except httpx.HTTPError as exc:
                raise HTTPException(status_code=502, detail="licence service down") from exc
            if resp.status_code >= 400:
                raise HTTPException(status_code=resp.status_code, detail="checkout not found")
            return resp.json()
        lic = store.by_session(session_id)
        if lic is None:
            raise HTTPException(status_code=404, detail="checkout session not found")
        return {"key": lic.key, "plan": lic.plan, "max_seats": lic.max_seats}

    @app.get("/api/licence/seats")
    def list_seats(request: Request) -> dict[str, Any]:
        user = require_user(request)
        addrs = {normalize_email(user.email)}
        rows = []
        for lic in store.by_email(user.email):
            rows.append({
                "key_hint": lic.key[:8] + "…",
                "plan": lic.plan,
                "max_seats": lic.max_seats,
                "seats": [
                    {
                        "seat_id": s.seat_id,
                        "device_name": s.device_name or "Unknown Mac",
                        "last_seen_utc": s.last_seen_utc,
                        "app_version": s.app_version,
                    }
                    for s in lic.seats if not s.revoked
                ],
            })
        return {"email": min(addrs) if addrs else "", "licences": rows}

    @app.post("/api/licence/seats/{seat_id}/reset")
    def reset_route(seat_id: str, request: Request) -> dict[str, Any]:
        user = require_user(request)
        for lic in store.by_email(user.email):
            try:
                seat = reset_seat(lic, seat_id)
            except SeatFull as exc:
                raise HTTPException(status_code=429, detail=str(exc)) from exc
            if seat is not None:
                store.put(lic)
                return {"reset": True, "seat_id": seat_id}
        raise HTTPException(status_code=404, detail="seat not found")

    # When VARIMO_LICENCE_SERVER points at a hosted licence service, activation
    # and renewal go there and this machine's own copy is never the authority.
    # Unset, everything stays local, which is fine for a single-operator build.
    remote = os.environ.get("VARIMO_LICENCE_SERVER", "").strip().rstrip("/")
    # A hosted server signs with its own key, so the local public map is wrong
    # for it unless the build also baked that key in.
    drop_local_keys = bool(remote)

    def _client(keys: dict[str, str]):
        from variant_maker.seatclient import SeatClient

        base = remote or "http://127.0.0.1:8000"
        return SeatClient(Path(data_dir) / "seat", base,
                          public_keys={} if drop_local_keys else keys)

    @app.get("/api/licence/this-mac")
    def this_mac() -> dict[str, Any]:
        gate = _client(_published_keys()).check()
        return {"state": gate.state, "reason": gate.reason,
                "days_left": round(gate.days_left, 1)}

    @app.post("/api/licence/this-mac")
    def activate_this_mac(body: dict) -> dict[str, Any]:
        key = str(body.get("key") or "").strip()
        if not key:
            raise HTTPException(status_code=400, detail="licence key required")
        client = _client(_published_keys())
        client.save_key(key)
        gate = client.activate()
        if gate.state != "active":
            raise HTTPException(status_code=409, detail=gate.reason)
        return {"state": gate.state, "reason": gate.reason}

    def _published_keys() -> dict[str, str]:
        return {KEY_ID: public_key_b64(private_key)}

    @app.get("/api/licence/status")
    def key_status(key: str = "") -> dict[str, Any]:
        lic = store.get(key)
        if lic is None:
            raise HTTPException(status_code=404, detail="unknown licence key")
        return {
            "plan": lic.plan,
            "max_seats": lic.max_seats,
            "used_seats": sum(1 for s in lic.seats if not s.revoked),
            "status": lic.status,
        }
