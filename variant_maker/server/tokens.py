"""Local machine tokens for the MCP front door.

The app authenticates them through the same bearer grant path HQ uses, so a
token is just a pre-authorised row in ``VARIMO_HQ_API_KEYS_JSON``. Only the
SHA256 digest is kept in the environment; the plaintext is written once to a
0600 file the MCP client reads.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from collections.abc import MutableMapping

ENV_KEYS = "VARIMO_HQ_API_KEYS_JSON"
# HQ's own config refuses more than 32 rows, so a 32nd mint would silently fail.
MAX_TOKENS = 28
DEFAULT_DAYS = 90
MIN_DAYS = 1
MAX_DAYS = 365
_SCOPES = "varimo:jobs"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _rows(raw: str) -> list[dict]:
    try:
        rows = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _prune(rows: list[dict], now: float) -> list[dict]:
    """Drop rows we cannot authenticate anyway: expired or malformed."""
    alive = []
    for row in rows:
        expiry = row.get("expires_at")
        stored = row.get("sha256", "")
        if not isinstance(expiry, (int, float)) or expiry <= now:
            continue
        if not isinstance(stored, str) or not re.fullmatch("[a-f0-9]{64}", stored):
            continue
        alive.append(row)
    return alive


def mint_token(
    environ: MutableMapping[str, str],
    workspace_id: str,
    email: str,
    days: int = DEFAULT_DAYS,
    now: float | None = None,
) -> tuple[str, str, float]:
    """Mint a fresh token and persist only its digest.

    Returns ``(token, digest, expires_at)``. Raises ``ValueError`` when the 32-row ceiling
    would be crossed even after pruning expired rows.
    """
    if not workspace_id or not email:
        raise ValueError("workspace_id and email are required")
    days = max(MIN_DAYS, min(MAX_DAYS, int(days)))
    import time

    now = time.time() if now is None else now
    rows = _prune(_rows(environ.get(ENV_KEYS, "")), now)
    if len(rows) >= MAX_TOKENS:
        raise ValueError(
            f"{MAX_TOKENS} live machine tokens already exist; revoke one first"
        )
    token = secrets.token_urlsafe(48)
    fingerprint = digest(token)
    expires_at = now + days * 86_400
    rows.append({
        "sha256": fingerprint,
        "expires_at": expires_at,
        "scope": _SCOPES,
        "workspace_id": workspace_id,
        "email": email,
        "model_scope": "workspace",
    })
    environ[ENV_KEYS] = json.dumps(rows)
    return token, fingerprint, expires_at


def revoke_token(environ: MutableMapping[str, str], fingerprint: str) -> bool:
    """Remove one row by digest. True when something was removed."""
    rows = _rows(environ.get(ENV_KEYS, ""))
    kept = [row for row in rows if row.get("sha256") != fingerprint]
    if len(kept) == len(rows):
        return False
    environ[ENV_KEYS] = json.dumps(kept)
    return True


def write_plaintext(path: str, token: str, expires_at: float) -> None:
    """0600 file the MCP client reads. The only place the token rests in clear."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"token": token, "expires_at": expires_at}, fh)
    os.chmod(path, 0o600)


def read_plaintext(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as fh:
            token = (json.load(fh) or {}).get("token")
    except (OSError, ValueError, AttributeError):
        return None
    return token if isinstance(token, str) and token else None
