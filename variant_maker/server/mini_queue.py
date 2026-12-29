"""Durable outbound worker queue for an explicitly selected private Mac runner.

The Studio retains authentication, job/artifact ownership and R2 credentials.
A dedicated worker token can claim one job and request short-lived URLs only for
that job's input/output objects. No inbound access to the Mac is necessary.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException

from .cancel import JobCancelled

PREFIX = "/api/mini-worker"
TERMINAL = {"done", "failed", "cancelled"}
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_SAFE_FILE = re.compile(r"^[A-Za-z0-9_.-]{1,180}$")


class MiniQueue:
    def __init__(self, root: str):
        self.path = str(Path(root) / "mini-worker.sqlite3")
        Path(root).mkdir(parents=True, exist_ok=True)
        with self.db() as d:
            d.execute("PRAGMA journal_mode=WAL")
            d.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY,payload TEXT NOT NULL,state TEXT NOT NULL,lease TEXT,events TEXT NOT NULL,error TEXT,created REAL NOT NULL,updated REAL NOT NULL)")
            d.execute("CREATE TABLE IF NOT EXISTS heartbeat (id INTEGER PRIMARY KEY, updated REAL NOT NULL)")

    @contextmanager
    def db(self):
        d = sqlite3.connect(self.path, timeout=20)
        d.row_factory = sqlite3.Row
        try:
            with d:
                yield d
        finally:
            d.close()

    def submit(self, payload: dict) -> str:
        job = payload["input"]
        sid = str(job["source_id"])
        if not _SAFE_ID.fullmatch(sid) or not str(job["source_key"]).startswith(f"inputs/{sid}/"):
            raise ValueError("Invalid source object")
        if job.get("quality_mode", "fast") != "fast":
            raise ValueError("Mac mini runner supports Fast quality only until HQ is separately verified")
        if not 1 <= int(job["count"]) <= 20:
            raise ValueError("Mac mini pack count must be 1–20")
        serialized = json.dumps(job, sort_keys=True, separators=(",", ":"))
        # Same payload is idempotent across control-plane restarts and lost responses.
        # Failed/cancelled work is intentionally not replayed automatically.
        jid = "mini-" + hashlib.sha256(serialized.encode()).hexdigest()[:32]
        now = time.time()
        with self.db() as d:
            d.execute("INSERT OR IGNORE INTO jobs VALUES (?,?, 'queued',NULL,'[]',NULL,?,?)", (jid, serialized, now, now))
        return jid

    def get(self, jid: str) -> dict | None:
        with self.db() as d:
            r = d.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if r is None:
            return None
        result = dict(r)
        result["payload"] = json.loads(result["payload"])
        result["events"] = json.loads(result["events"])
        return result

    def claim(self) -> dict | None:
        now = time.time()
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE")
            d.execute("INSERT INTO heartbeat VALUES (1,?) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated", (now,))
            # Fail closed on a lost worker. Never start a second job while a prior claim
            # could still be rendering/uploading. Operator reconciliation releases it.
            if d.execute("SELECT 1 FROM jobs WHERE state='running' LIMIT 1").fetchone():
                return None
            r = d.execute("SELECT id,payload FROM jobs WHERE state='queued' ORDER BY created LIMIT 1").fetchone()
            if r is None:
                return None
            lease = secrets.token_urlsafe(32)
            d.execute("UPDATE jobs SET state='running',lease=?,updated=? WHERE id=?", (lease, now, r["id"]))
            return {"id":r["id"],"input":json.loads(r["payload"]),"lease":lease}

    def leased(self, jid: str, lease: str) -> dict:
        r = self.get(jid)
        if not r or r["state"] != "running" or not hmac.compare_digest(r["lease"] or "", lease):
            raise HTTPException(409, "Job is not currently leased to this worker")
        return r

    def event(self, jid: str, lease: str, seq: int, chunk: dict):
        if chunk.get("type") not in ("progress", "result"):
            raise HTTPException(400, "Unsupported event")
        encoded = json.dumps(chunk, separators=(",", ":"))
        if len(encoded) > 250_000:
            raise HTTPException(413, "Event too large")
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE")
            r = d.execute("SELECT state,lease,events FROM jobs WHERE id=?", (jid,)).fetchone()
            if not r or not hmac.compare_digest(r["lease"] or "", lease):
                raise HTTPException(409, "Invalid lease")
            events = json.loads(r["events"])
            if seq < len(events) and seq >= 0 and events[seq] == chunk:
                return  # safe replay after lost acknowledgement, including final result
            if r["state"] != "running" or seq != len(events) or seq > 20000:
                raise HTTPException(409, "Unexpected event sequence/state")
            events.append(chunk)
            state = "done" if chunk["type"] == "result" else "running"
            d.execute("UPDATE jobs SET events=?,state=?,updated=? WHERE id=?", (json.dumps(events), state, time.time(), jid))

    def fail(self, jid: str, lease: str):
        self.leased(jid, lease)
        with self.db() as d:
            d.execute("UPDATE jobs SET state='failed',error='Local worker failed; verify output before retrying',updated=? WHERE id=? AND state='running' AND lease=?",(time.time(),jid,lease))

    def cancel(self, jid: str):
        with self.db() as d:
            d.execute("UPDATE jobs SET state='cancelled',updated=? WHERE id=? AND state IN ('queued','running')",(time.time(),jid))

    def status(self) -> dict:
        with self.db() as d:
            counts = dict(d.execute("SELECT state,count(*) FROM jobs GROUP BY state"))
            heartbeat = d.execute("SELECT updated FROM heartbeat WHERE id=1").fetchone()
        return {"counts":counts,"worker_seen":heartbeat[0] if heartbeat else None}


class MiniQueueClient:
    def __init__(self, queue: MiniQueue, *, poll: float = 2, timeout: float = 7200):
        self.queue, self.poll, self.timeout = queue, poll, timeout

    def stream_run(self, payload, cancel_token=None):
        if cancel_token is not None and cancel_token.is_set():
            raise JobCancelled()
        yield from self.stream_resume(self.queue.submit(payload), cancel_token)

    def stream_resume(self, job_id, cancel_token=None):
        if not job_id.startswith("mini-"):
            raise RuntimeError("Cannot resume another runner's job on Mac mini")
        if cancel_token is not None:
            cancel_token.bind_runpod(job_id, "", {})
        seen = 0
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if cancel_token is not None and cancel_token.is_set():
                self.queue.cancel(job_id)
                raise JobCancelled()
            row = self.queue.get(job_id)
            if row is None:
                raise RuntimeError("Mac mini job record missing; do not replay blindly")
            for chunk in row["events"][seen:]:
                yield chunk
                seen += 1
            if row["state"] == "done":
                return
            if row["state"] == "cancelled":
                raise JobCancelled()
            if row["state"] == "failed":
                raise RuntimeError(row["error"] or "Mac mini worker failed")
            time.sleep(self.poll)
        self.queue.cancel(job_id)
        raise RuntimeError("Mac mini job timed out; reconcile outputs before retry")


class MiniFastRunner:
    """Opt-in Fast routing only. Existing HQ and non-Mac jobs remain on their
    original runner. Never silently fall back to a second render after failure."""
    def __init__(self, mini, existing):
        self.mini, self.existing = mini, existing

    def run(self, *args, **kwargs):
        target = self.mini if kwargs.get("quality_mode", "fast") == "fast" else self.existing
        return target.run(*args, **kwargs)

    def resume_run(self, *args, **kwargs):
        target = self.mini if str(kwargs.get("runpod_job_id", "")).startswith("mini-") else self.existing
        return target.resume_run(*args, **kwargs)

    def fetch_outputs(self, *args, **kwargs):
        return self.mini.fetch_outputs(*args, **kwargs)

    def list_outputs(self, *args, **kwargs):
        return self.mini.list_outputs(*args, **kwargs)

    def fetch_output_as(self, *args, **kwargs):
        return self.mini.fetch_output_as(*args, **kwargs)


def mini_router(queue: MiniQueue, objects, token: str) -> APIRouter:
    if len(token) < 32:
        raise ValueError("VARIMO_MINI_WORKER_TOKEN must be at least 32 characters")

    def auth(authorization: str = Header(default="")):
        if not hmac.compare_digest(authorization, "Bearer " + token):
            raise HTTPException(401, "Invalid worker credential")

    router = APIRouter(prefix=PREFIX, dependencies=[Depends(auth)])

    @router.get("/status")
    def status():
        return queue.status()

    @router.post("/claim")
    def claim():
        return queue.claim()

    @router.get("/{jid}/input")
    def source(jid: str, x_worker_lease: str = Header(default="")):
        job = queue.leased(jid, x_worker_lease)["payload"]
        return {"url":objects.presign_get(job["source_key"], expires=900)}

    @router.post("/{jid}/output/{name}")
    def output(jid: str, name: str, x_worker_lease: str = Header(default="")):
        job = queue.leased(jid,x_worker_lease)["payload"]
        if not _SAFE_FILE.fullmatch(name) or name in (".","..") or Path(name).suffix.lower() not in (".mp4",".jpg",".png",".json"):
            raise HTTPException(400,"Invalid output filename")
        return {"url":objects.presign_put(f"outputs/{job['source_id']}/{name}", expires=900)}

    @router.post("/{jid}/event/{seq}")
    def event(jid: str, seq: int, chunk: dict, x_worker_lease: str = Header(default="")):
        if chunk.get("type") == "result":
            row = queue.get(jid)
            if not row or not hmac.compare_digest(row.get("lease") or "",x_worker_lease):
                raise HTTPException(409,"Invalid lease")
            # Confirm every reported artifact was written to the correct source prefix.
            sid = row["payload"]["source_id"]
            prefix = f"outputs/{sid}/"
            variants = chunk.get("variants") or []
            names = [v.get("filename", "") for v in variants]
            if len(names) != int(row["payload"]["count"]) or len(set(names)) != len(names):
                raise HTTPException(400,"Incorrect returned variant count")
            if any(not isinstance(n,str) or not _SAFE_FILE.fullmatch(n) or not n.endswith(".mp4") for n in names):
                raise HTTPException(400,"Invalid returned filenames")
            expected = {prefix+n for n in names} | {prefix+"manifest.json"}
            if chunk.get("manifest_key") != prefix+"manifest.json" or any(v.get("key") != prefix+n for v,n in zip(variants,names)):
                raise HTTPException(400,"Invalid returned keys")
            if not expected <= set(objects.list_prefix(prefix)):
                raise HTTPException(409,"Output files not all present")
        queue.event(jid,x_worker_lease,seq,chunk)
        return {"ok":True}

    @router.post("/{jid}/fail")
    def fail(jid: str,x_worker_lease: str = Header(default="")):
        queue.fail(jid,x_worker_lease)
        return {"ok":True}

    return router
