"""HTTP client for a local Varimo API. No business logic lives here."""
from __future__ import annotations

import json
import os
from typing import Any

import httpx

TOKEN_ENV = "VARIANT_MCP_TOKEN"
TOKEN_FILE_ENV = "VARIANT_MCP_TOKEN_FILE"
BASE_ENV = "VARIANT_API"
DEFAULT_BASE = "http://127.0.0.1:8000"
DEFAULT_TOKEN_FILE = ".vmdata/auth/mcp_token"


class ApiError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"{status}: {detail}")


def resolve_token() -> str:
    token = (os.environ.get(TOKEN_ENV) or "").strip()
    if token:
        return token
    path = (os.environ.get(TOKEN_FILE_ENV) or DEFAULT_TOKEN_FILE)
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as fh:
            token = (json.load(fh) or {}).get("token") or ""
    except (OSError, ValueError, AttributeError):
        token = ""
    if not token:
        raise RuntimeError(
            f"no machine token. Run `variant-mcp-token`, or set {TOKEN_ENV}."
        )
    return token


class Api:
    def __init__(self, base: str | None = None, token: str | None = None) -> None:
        self.base = (base or os.environ.get(BASE_ENV) or DEFAULT_BASE).rstrip("/")
        self._token = token

    @property
    def token(self) -> str:
        if self._token is None:
            self._token = resolve_token()
        return self._token

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base,
            headers={"authorization": f"Bearer {self.token}"},
            timeout=httpx.Timeout(60.0, connect=5.0),
        )

    def request(self, method: str, path: str, **kw: Any) -> Any:
        with self._client() as c:
            r = c.request(method, path, **kw)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail") or r.text
            except ValueError:
                detail = r.text
            raise ApiError(r.status_code, str(detail)[:800])
        if not r.content:
            return None
        return r.json()

    def get(self, path: str, **kw: Any) -> Any:
        return self.request("GET", path, **kw)

    def post(self, path: str, **kw: Any) -> Any:
        return self.request("POST", path, **kw)
