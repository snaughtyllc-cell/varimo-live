"""`variant-launch` — one command that brings Varimo up on this Mac.

Starts the API and the web UI on loopback, seeds a local admin, signs a one-use
grant and opens the browser already logged in. Second run reuses everything.

Loopback only. Nothing here is meant to face a LAN or the internet.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import httpx

ADMIN_FILE = "launch_admin.json"
# Next bakes the rewrite target in at build time, so this port is not free.
API_PORT = 8000
# Fixed so a phone or another Mac can bookmark the address and reach it over
# Tailscale. It falls back to a free port if something else already holds it.
WEB_PORT = 8420
GRANT_FILE = "launch_grant.json"
DEFAULT_EMAIL = "you@varimo.local"
# Set by SIGINT/SIGTERM. The run loop watches it so the cleanup below always runs;
# without it a signal kills Python outright and leaves the API and web server behind.
STOP = False


def _request_stop(_signum, _frame) -> None:
    global STOP
    STOP = True


def _bundle_env(root: Path) -> dict[str, str]:
    """Put the bundled ffmpeg (with its own libraries) first when running frozen."""
    bin_dir = root / "bundle" / "bin"
    if not (bin_dir / "ffmpeg").is_file():
        return {}
    return {
        "PATH": f"{bin_dir}:/usr/sbin:/sbin:{os.environ.get('PATH', '')}",
        "DYLD_FALLBACK_LIBRARY_PATH": (
            f"{root / 'bundle' / 'lib'}:{os.environ.get('DYLD_FALLBACK_LIBRARY_PATH', '')}"
        ),
    }


def lease_key_path(root: Path) -> Path | None:
    """A bundled build ships its signing key beside the code, never in the data dir."""
    path = root / "lease-key.pem"
    return path if path.is_file() else None


def renew_once(data_dir: Path, keys_json: str) -> None:
    """Refresh the lease once at boot. No-op without a key or a hardware id."""
    from variant_maker.seatclient import SeatClient

    keys = json.loads(keys_json) if keys_json.strip() else None
    client = SeatClient(data_dir / "seat", f"http://127.0.0.1:{API_PORT}", public_keys=keys)
    if client.key():
        client.renew()


def check_seat(data_dir: Path, keys_json: str):
    """Verify this Mac's lease. Unlicensed still starts so activation is reachable."""
    from variant_maker.seatclient import SeatClient

    keys = json.loads(keys_json) if keys_json.strip() else None
    client = SeatClient(data_dir / "seat", f"http://127.0.0.1:{API_PORT}", public_keys=keys)
    return client.check()


def parent_gone() -> bool:
    """The wrapper was killed (SIGKILL, crash) and we were reparented to launchd.

    Covers the cases a signal handler cannot: the children are started in their
    own sessions, so without this they outlive the wrapper and hold port 8000.
    """
    return os.getppid() == 1


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(("127.0.0.1", port)) == 0


def find_free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(url: str, seconds: float) -> bool:
    """Wait for the URL. Aborts early on SIGTERM so a quit during startup still
    reaches ``finally`` and reaps anything already spawned."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if STOP or parent_gone():
            return False
        try:
            if httpx.get(url, timeout=1.0).status_code < 500:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    return False


def ensure_admin(auth_dir: Path) -> str:
    """Idempotent: reuse the launch admin, or create the only workspace."""
    from variant_maker.server.tenants import TenantStore, UserInfo

    marker = auth_dir / ADMIN_FILE
    if marker.is_file():
        data = json.loads(marker.read_text())
        return data["email"]
    email = (os.environ.get("VARIMO_LAUNCH_EMAIL") or DEFAULT_EMAIL).strip().lower()
    store = TenantStore(str(auth_dir / "tenants.json"))
    ws = store.create_workspace(name="Local")
    store.upsert_user(UserInfo(email=email, name="You", workspace_id=ws.id, role="owner"))
    marker.write_text(json.dumps({"email": email, "workspace_id": ws.id}))
    return email


def sign_grant(secret: str, email: str) -> str:
    """One-use nonce over the HQ SSO HMAC scheme."""
    from variant_maker.server.hq_sso import sign_hq_token

    now = time.time()
    claims = {
        "iss": "hq", "aud": "varimo", "sub": "launch", "email": email, "name": "You",
        "jti": secrets.token_hex(16), "iat": now, "exp": now + 60, "role": "admin",
    }
    return sign_hq_token(claims, secret)


def write_grant(path: Path, token: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump({"token": token}, fh)


def token_for(data_dir: Path) -> str:
    """Reuse a live machine token, or mint one for the MCP front door."""
    from variant_maker.server import tokens

    marker = data_dir / "auth" / ADMIN_FILE
    email = json.loads(marker.read_text())["email"]
    ws_id = json.loads(marker.read_text())["workspace_id"]

    path = data_dir / "auth" / "mcp_token"
    existing = tokens.read_plaintext(str(path))
    if existing:
        try:
            import time as _t
            expiry = json.loads(path.read_text()).get("expires_at") or 0
            if expiry > _t.time() + 86_400:
                return existing
        except (OSError, ValueError):
            pass
    env: dict[str, str] = {}
    token, _digest, expires = tokens.mint_token(env, ws_id, email, 90)
    tokens.write_plaintext(str(path), token, expires)
    return token


def log_line(msg: str, log_dir: Path) -> None:
    print(msg, flush=True)
    with open(log_dir / "launch.log", "a", encoding="utf-8") as fh:
        fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def main() -> None:
    p = argparse.ArgumentParser(prog="variant-launch")
    p.add_argument("--data-dir", default=None,
                   help="default: ~/Library/Application Support/Varimo")
    p.add_argument("--no-open", action="store_true")
    p.add_argument("--rebuild", action="store_true", help="force a fresh web build")
    p.add_argument("--url-file", default=None, help="write the UI URL here once it is up")
    p.add_argument("--licence", action="store_true",
                   help="block startup unless this Mac holds a valid seat lease")
    p.add_argument("--lease-keys", default="", help="JSON map of lease key id to public key")
    args = p.parse_args()
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)

    root = Path(__file__).resolve().parent.parent
    data_dir = (Path(args.data_dir) if args.data_dir
                else Path.home() / "Library" / "Application Support" / "Varimo").resolve()
    auth_dir = data_dir / "auth"
    auth_dir.mkdir(parents=True, exist_ok=True)
    log_dir = data_dir / "logs"
    log_dir.mkdir(exist_ok=True)

    web = root / "web"
    node = root / "bundle" / "bin" / "node"
    bundled_python = root / "bundle" / "python" / "bin" / "python3"
    python = bundled_python if bundled_python.is_file() else Path(sys.executable)
    for needed in (web / "package.json", python):
        if not needed.exists():
            raise SystemExit(f"missing {needed}")

    if args.licence:
        # The .app passes keys in the environment; the flag is for hand runs.
        keys_json = args.lease_keys or os.environ.get("VARIMO_LEASE_KEYS", "")
        # Never exit here: the API is where activation and renewal live, so a
        # blocked launch must still start or the user can never recover.
        gate = check_seat(data_dir, keys_json)
        expired = gate.state == "blocked" and gate.reason.startswith("licence lease expired")
        if gate.state != "blocked" or expired:
            try:
                renew_once(data_dir, keys_json)
            except Exception as exc:  # renewal is best effort; the lease still gates
                log_line(f"seat: renew skipped ({type(exc).__name__})", log_dir)
            gate = check_seat(data_dir, keys_json)
        if gate.state == "blocked":
            log_line(f"seat: blocked ({gate.reason}) - starting for renewal", log_dir)
        else:
            log_line(f"seat: {gate.state} {gate.reason}".strip(), log_dir)

    if port_in_use(API_PORT):
        raise SystemExit(
            f"port {API_PORT} is already in use - Varimo (or another API) may already be running"
        )

    email = ensure_admin(auth_dir)
    # A bundle ships a prebuilt UI and no npm; only a source checkout rebuilds.
    can_build = shutil.which("npm") is not None
    needs_build = (args.rebuild or not (web / ".next").is_dir()
                   or not (web / "node_modules").is_dir())
    if needs_build and not can_build:
        raise SystemExit(f"the UI is not built and npm is missing; see {web}")
    if needs_build:
        log_line("first run: installing and building the UI (a few minutes)...", log_dir)
        build_env = {**os.environ, "API_PROXY_TARGET": f"http://127.0.0.1:{API_PORT}"}
        for cmd in (["npm", "ci", "--no-audit", "--no-fund"], ["npm", "run", "build"]):
            run = subprocess.run(cmd, check=False, cwd=web, env=build_env,
                                    capture_output=True, text=True)
            if run.returncode != 0:
                (log_dir / "build.log").write_text(run.stdout + run.stderr)
                raise SystemExit(f"{' '.join(cmd)} failed; see {log_dir / 'build.log'}")

    from variant_maker.server import tokens
    from variant_maker.server.sessions import SECRET_ENV, load_or_create_secret

    secret = load_or_create_secret(str(auth_dir / "secret"), environ={})
    sso_secret = secrets.token_urlsafe(32)
    env = {
        **os.environ,
        **_bundle_env(root),
        "VARIANT_AUTH_ADMIN_EMAIL": email,
        SECRET_ENV: secret,
        "VARIMO_SSO_SECRET": sso_secret,
        **({"VARIMO_LEASE_KEY_PEM": str(key)} if (key := lease_key_path(root)) else {}),
        tokens.ENV_KEYS: json.dumps([{
            "sha256": hashlib.sha256(token_for(data_dir).encode()).hexdigest(),
            "expires_at": time.time() + 90 * 86_400,
            "scope": "varimo:jobs", "workspace_id": json.loads(
                (auth_dir / ADMIN_FILE).read_text())["workspace_id"],
            "email": email, "model_scope": "workspace",
        }]),
    }

    api_port = API_PORT
    web_port = WEB_PORT if not port_in_use(WEB_PORT) else find_free_port()
    procs: list[subprocess.Popen] = []
    try:
        api_log = open(log_dir / "api.log", "a", encoding="utf-8")
        api = subprocess.Popen(
            [str(python), "-m", "variant_maker.server.cli", "--host", "127.0.0.1",
             "--port", str(api_port), "--data-dir", str(data_dir)],
            cwd=root, env=env, stdout=api_log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        procs.append(api)
        if not wait_http(f"http://127.0.0.1:{api_port}/api/health", 40):
            raise SystemExit(f"API did not start; see {log_dir / 'api.log'}")

        # Frozen builds ship a prebuilt Next server and their own node; a source
        # checkout still uses npm/next start.
        web_log = open(log_dir / "web.log", "a", encoding="utf-8")
        ui_cmd = (
            [str(node), "server.js"]
            if node.is_file() and (web / "server.js").is_file()
            else ["npm", "run", "start", "--", "-p", str(web_port)]
        )
        ui = subprocess.Popen(
            ui_cmd,
            cwd=web,
            env={**env, "API_PROXY_TARGET": f"http://127.0.0.1:{api_port}",
                 "PORT": str(web_port), "HOSTNAME": "0.0.0.0"},
            stdout=web_log, stderr=subprocess.STDOUT, start_new_session=True,
        )
        procs.append(ui)
        if not wait_http(f"http://127.0.0.1:{web_port}/login", 60):
            raise SystemExit(f"UI did not start; see {log_dir / 'web.log'}")

        # The browser does the exchange so the session cookie lands in its jar.
        grant = sign_grant(sso_secret, email)
        write_grant(auth_dir / GRANT_FILE, grant)
        url = f"http://127.0.0.1:{web_port}/sso/hq#token={grant}"
        if args.url_file:
            Path(args.url_file).write_text(url)
        log_line(f"Varimo is up: http://127.0.0.1:{web_port}/", log_dir)
        log_line(f"API {api_port} | web {web_port} | data {data_dir}", log_dir)
        log_line(f"MCP token file: {auth_dir / 'mcp_token'}", log_dir)
        if not args.no_open:
            webbrowser.open(url)
        log_line("Press Ctrl-C to stop.", log_dir)
        while not STOP and not parent_gone() and all(proc.poll() is None for proc in procs):
            time.sleep(1)
        if not STOP:
            log_line("A process exited; see the logs in " + str(log_dir), log_dir)
            # Non-zero: the wrapper alerts on an unexpected death, so a crash
            # must not look like a clean quit.
            raise SystemExit(1)
    finally:
        if args.url_file:
            try:
                os.remove(args.url_file)
            except OSError:
                pass
        # npm spawns next as a grandchild; signal the group so nothing is orphaned.
        for proc in reversed(procs):
            try:
                os.killpg(proc.pid, 15)
            except (ProcessLookupError, PermissionError):
                proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    main()
