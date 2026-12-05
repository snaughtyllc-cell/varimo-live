"""`variant-server` — launch the local control-plane API."""
from __future__ import annotations

import argparse
import os
import sys

from fastapi import FastAPI

from .app import create_app
from .drive_config import ENV_SA_JSON
from .jobs import JobStore
from .tenants import TenantStore, auth_required, combined_admin_emails
from .runner import LocalRunner, RoutingRunner, Runner, fast_local_max_from_env
from .runpod_client import HttpRunPodClient
from .runpod_runner import RunPodServerlessRunner
from .storage import S3ObjectStore, object_store_from_env
from .workspace import Workspace

_RUNPOD_ENV = ("RUNPOD_ENDPOINT_ID", "RUNPOD_API_KEY", "R2_ENDPOINT", "R2_BUCKET",
               "R2_ACCESS_KEY", "R2_SECRET_KEY")
FAST_ENDPOINT_ENV = "RUNPOD_FAST_ENDPOINT_ID"


def resolve_runner(kind: str | None) -> str:
    """Explicit --runner wins. Otherwise use RunPod when its env is complete."""
    if kind:
        return kind
    if all(os.environ.get(k) for k in _RUNPOD_ENV):
        return "runpod"
    return "local"


def _fast_endpoint_id() -> str | None:
    raw = (os.environ.get(FAST_ENDPOINT_ENV) or "").strip()
    return raw or None


def make_runner(kind: str, object_store: S3ObjectStore | None = None) -> Runner:
    if kind == "local":
        return LocalRunner()
    if kind == "runpod":
        missing = [k for k in _RUNPOD_ENV if not os.environ.get(k)]
        if missing:
            raise SystemExit(f"--runner runpod requires env vars: {', '.join(missing)}")
        store = object_store if object_store is not None else S3ObjectStore(
            endpoint_url=os.environ["R2_ENDPOINT"], bucket=os.environ["R2_BUCKET"],
            access_key=os.environ["R2_ACCESS_KEY"], secret_key=os.environ["R2_SECRET_KEY"])
        api_key = os.environ["RUNPOD_API_KEY"]
        gpu = RunPodServerlessRunner(
            store,
            HttpRunPodClient(endpoint_id=os.environ["RUNPOD_ENDPOINT_ID"], api_key=api_key),
        )
        fast_id = _fast_endpoint_id()
        fast = None
        if fast_id:
            fast = RunPodServerlessRunner(
                store,
                HttpRunPodClient(endpoint_id=fast_id, api_key=api_key),
            )
        return RoutingRunner(
            LocalRunner(),
            gpu,
            fast_remote=fast,
            max_local_fast=fast_local_max_from_env(),
        )
    raise SystemExit(f"unknown runner: {kind!r}")


def build_app(
    data_dir: str,
    runner_kind: str = "local",
    auth_environ: dict | None = None,
) -> FastAPI:
    ws = Workspace(data_dir)
    objects = object_store_from_env()
    return create_app(
        JobStore(ws, make_runner(runner_kind, object_store=objects), object_store=objects),
        sa_json_path=os.environ.get(ENV_SA_JSON),
        oauth_token_path=ws.oauth_token_path(),
        enable_workflow_poller=True,
        auth_environ=auth_environ,
    )


def main() -> None:
    p = argparse.ArgumentParser(prog="variant-server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--data-dir", default="./.vmdata")
    p.add_argument("--runner", choices=("local", "runpod"), default=None,
                    help="default: runpod when RUNPOD_* + R2_* env is set, else local")
    args = p.parse_args()

    # Snapshot so a token minted while this process runs is not half-applied:
    # the mint command prints the restart instruction.
    import uvicorn
    uvicorn.run(build_app(args.data_dir, resolve_runner(args.runner), dict(os.environ)),
                host=args.host, port=args.port)
    sys.exit(0)


def token_main() -> None:
    """`variant-mcp-token` — mint or revoke the MCP front door's local token."""
    from . import tokens

    p = argparse.ArgumentParser(prog="variant-mcp-token")
    p.add_argument("--data-dir", default="./.vmdata")
    p.add_argument("--email", help="account email; defaults to the single admin user")
    p.add_argument("--days", type=int, default=tokens.DEFAULT_DAYS)
    p.add_argument("--out", help="plaintext token file; default <data-dir>/auth/mcp_token")
    p.add_argument("--revoke", metavar="SHA256", help="remove an existing token digest")
    args = p.parse_args()

    env = dict(os.environ)
    if not auth_required(env):
        raise SystemExit("Studio login is off; set VARIANT_AUTH_ADMIN_EMAIL first.")
    store = TenantStore(os.path.join(args.data_dir, "auth", "tenants.json"))

    if args.revoke:
        if not tokens.revoke_token(env, args.revoke):
            raise SystemExit(f"no token with that digest in {tokens.ENV_KEYS}")
        print(f"revoked {args.revoke}")
        print("restart variant-server to apply.")
        return

    admins = {a.lower() for a in combined_admin_emails(env).split(",") if a}
    users = [u for u in store.list_users() if u.workspace_id]
    if args.email:
        user = store.get_user(args.email)
        if user is None:
            raise SystemExit(f"unknown email: {args.email}")
        if not user.workspace_id:
            raise SystemExit(f"{user.email} has no workspace yet")
    else:
        owned = [u for u in users if u.email in admins] or users
        if len(owned) != 1:
            names = ", ".join(u.email for u in owned) or "none"
            raise SystemExit(f"pick one with --email ({len(owned)} candidates: {names})")
        user = owned[0]

    token, fingerprint, expires_at = tokens.mint_token(
        env, user.workspace_id, user.email, args.days,
    )
    path = args.out or os.path.join(args.data_dir, "auth", "mcp_token")
    tokens.write_plaintext(path, token, expires_at)
    print(f"token for {user.email} ({user.workspace_id}), {args.days}d -> {path}")
    print(f"digest {fingerprint}")
    print()
    print("Windows/macOS long-running server: export the config, then restart.")
    print(f"  export {tokens.ENV_KEYS}='{env[tokens.ENV_KEYS]}'")
    print("Point the MCP client at that file (it is 0600), or paste the token.")
    sys.exit(0)


if __name__ == "__main__":
    main()
