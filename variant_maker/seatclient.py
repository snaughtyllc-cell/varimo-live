"""App-side seat client: hardware id, licence cache, and launch gate.

The install id is recomputed from IOPlatformUUID on every launch and never
stored, so a copied application-support folder carries a lease that does not
match the machine it lands on.
"""
from __future__ import annotations

import base64
import datetime as _dt
import json
import os
import platform
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from variant_maker.server.licence import Clock, install_id, verify_lease

RENEW_AT = 0.5  # start renewing after half the lease has run
RETRY_S = 300  # renew failed (offline, 429): try again well before the hour is up
OFFLINE_WARN_S = 7 * 86_400


def platform_uuid() -> str | None:
    """IOPlatformUUID, or None if ioreg is unavailable."""
    try:
        out = subprocess.run(
            ["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        if "IOPlatformUUID" in line and "=" in line:
            return line.split("=", 1)[1].strip().strip('"')
    return None


def device_name() -> str:
    try:
        return subprocess.run(
            ["/usr/sbin/scutil", "--get", "ComputerName"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip() or platform.node()
    except (OSError, subprocess.SubprocessError):
        return platform.node()


@dataclass
class Gate:
    """What the launcher should do after a check."""
    state: str  # active | grace | offline | blocked | unlicensed
    reason: str = ""
    days_left: float = 0.0


class SeatClient:
    def __init__(self, state_dir: Path, base_url: str, *, public_keys: dict[str, str] | None = None):
        self.dir = state_dir
        self.base = base_url.rstrip("/")
        self.lease_path = state_dir / "lease.json"
        self.key_path = state_dir / "licence.key"
        self.clock = Clock(str(state_dir / "clock.json"))
        # Keys compiled into the build are the only ones trusted. A hosts-file
        # entry pointing at a fake server must not be able to mint a lease.
        self._pinned = dict(public_keys or {})
        self._keys = dict(self._pinned)
        # Keys fetched at activation are cached so the lease still verifies with
        # the server unreachable. Without this, going offline reads as "forged".
        self._keys_path = state_dir / "keys.json"
        if not self._keys:
            try:
                stored = json.loads(self._keys_path.read_text(encoding="utf-8"))
                if isinstance(stored, dict):
                    self._keys = {str(k): str(v) for k, v in stored.items()}
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._iid: str | None = None

    # --- identity -------------------------------------------------------
    def install_id(self) -> str | None:
        uuid = platform_uuid()
        return install_id(uuid) if uuid else None

    def refresh_identity(self) -> str | None:
        self._iid = self.install_id()
        return self._iid

    def key(self) -> str:
        try:
            return self.key_path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def save_key(self, raw: str) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.key_path.write_text(raw.strip(), encoding="utf-8")
        os.chmod(self.key_path, 0o600)

    # --- network --------------------------------------------------------
    def _post(self, path: str, payload: dict) -> httpx.Response:
        return httpx.post(f"{self.base}{path}", json=payload, timeout=10.0)

    def _body(self, iid: str) -> dict:
        return {
            "key": self.key(),
            "install_id": iid,
            "device_name": device_name()[:64],
            "app_version": os.environ.get("VARIMO_VERSION", "dev")[:32],
            "os_version": platform.platform()[:32],
        }

    def fetch_keys(self) -> None:
        try:
            row = httpx.get(f"{self.base}/api/licence/pubkey", timeout=5.0).json()
        except (httpx.HTTPError, ValueError):
            return
        kid, key = row.get("kid"), row.get("key")
        if not isinstance(kid, str) or not isinstance(key, str):
            return
        if self._pinned:
            if kid not in self._pinned:
                return
            # A baked key always wins, even if an earlier fetch replaced it.
            self._keys[kid] = self._pinned[kid]
            return
        if self._keys.get(kid) == key and self._keys_path.is_file():
            return
        self._keys[kid] = key
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._keys_path.write_text(json.dumps(self._keys), encoding="utf-8")
        except OSError:
            pass

    def activate(self) -> Gate:
        iid = self.refresh_identity()
        if iid is None:
            return Gate("unlicensed", "could not read a hardware id")
        if not self.key():
            return Gate("unlicensed", "no licence key yet")
        self.fetch_keys()
        try:
            resp = self._post("/api/licence/activate", self._body(iid))
        except httpx.HTTPError as exc:
            return Gate("offline", f"activation failed: {type(exc).__name__}")
        if resp.status_code >= 400:
            return Gate("blocked", _detail(resp, f"HTTP {resp.status_code}"))
        if not self._store_lease(resp.json()["lease"]):
            return Gate("blocked", "server lease did not verify")
        return Gate("active")

    def renew(self) -> bool:
        iid = self.refresh_identity()
        if iid is None or not self.key():
            return False
        try:
            resp = self._post("/api/licence/renew", self._body(iid))
        except httpx.HTTPError:
            return False
        if resp.status_code == 403:  # only an explicit revocation drops the lease
            self._clear_lease()
            return False
        if resp.status_code == 409:
            # Unknown seat after a restore (or a lost write): claim it again.
            return self.activate().state == "active"
        if resp.status_code >= 400:
            # 402 lapsed: keep the cached lease; it is still the honest thing to
            # honour until its own exp runs out.
            return False
        return self._store_lease(resp.json()["lease"])

    # --- lease ----------------------------------------------------------
    def _store_lease(self, token: str) -> bool:
        """Refuse to keep a lease that will not verify; a bad one blocks forever."""
        claimed = self._read_claims(token)
        if not claimed:
            return False
        self.dir.mkdir(parents=True, exist_ok=True)
        exp = claimed.get("exp")
        self.lease_path.write_text(
            json.dumps({"token": token, "exp": exp, "iat": claimed.get("iat")}),
            encoding="utf-8",
        )
        return True

    def _clear_lease(self) -> None:
        try:
            self.lease_path.unlink()
        except OSError:
            pass

    def _load_lease(self) -> dict:
        try:
            return json.loads(self.lease_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            return {}

    def _read_claims(self, token: str) -> dict:
        for kid, key in self._keys.items():
            claims = verify_lease(token, key_public(key))
            if claims is not None and claims.get("kid", kid) == kid:
                return claims
        return {}

    def check(self) -> Gate:
        """Signature, machine binding, expiry and clock, in that order."""
        iid = self.refresh_identity()
        if iid is None:
            return Gate("unlicensed", "could not read a hardware id")
        if not self.key():
            return Gate("unlicensed", "no licence key yet")
        cached = self._load_lease()
        if not cached.get("token"):
            return Gate("unlicensed", "this Mac is not activated")
        self.fetch_keys()
        claims = self._read_claims(cached["token"])
        if not claims:
            return Gate("blocked", "lease is invalid")
        if claims.get("install_id") != iid:
            return Gate("blocked", "this licence was activated on a different Mac")
        now = time.time()
        # A wound-back clock must not buy time: judge expiry against the later
        # of the real clock and the high-water mark.
        judge_at = max(now, self.clock.read())
        rolled = self.clock.rolled_back(now)
        self.clock.bump(now)
        exp = float(claims.get("exp") or 0)
        left = exp - judge_at
        if left <= 0:
            return Gate("blocked", "licence lease expired; go online to renew")
        if rolled:
            return Gate("grace", "clock was rolled back; go online to renew")
        if left < OFFLINE_WARN_S:
            return Gate("offline", f"{left / 86_400:.0f} days offline left")
        return Gate("active")

    # --- background -----------------------------------------------------
    def start_renewer(self, on_change=None) -> None:
        if self._thread and self._thread.is_alive():
            return

        def loop() -> None:
            wait = 3_600
            while not self._stop.wait(wait):
                wait = 3_600
                cached = self._load_lease()
                iat = float(cached.get("iat") or 0)
                lifetime = float(cached.get("exp") or 0) - iat
                if lifetime > 0 and time.time() - iat < lifetime * RENEW_AT:
                    continue
                if not self.renew():
                    wait = RETRY_S  # a 429 or a dropped link must not cost the hour
                    continue
                if on_change:
                    on_change(self.check())

        self._thread = threading.Thread(target=loop, name="seat-renew", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def _detail(resp: httpx.Response, fallback: str) -> str:
    """FastAPI detail can be a string or {"code","message"}; a proxy may send HTML."""
    try:
        body = resp.json()
    except ValueError:
        return fallback
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("code") or fallback)
    return str(detail or fallback)


def key_public(b64: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    return Ed25519PublicKey.from_public_bytes(base64_decode(b64))


def base64_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def compiled_keys() -> dict[str, str]:
    """Keys baked in at build time; the file next to the app wins during development."""
    raw = os.environ.get("VARIMO_LEASE_KEYS", "").strip()
    if raw:
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return {}


def days_left(token: str, keys: dict[str, str]) -> float:
    for key in keys.values():
        claims = verify_lease(token, key_public(key))
        if claims:
            return max(0.0, float(claims["exp"]) - time.time()) / 86_400
    return 0.0


def utc_now() -> str:
    return _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
