"""Outbound Mac mini worker. Run with the upgraded engine on the mounted drive.
Only an HTTPS worker token is stored locally. R2 URLs are scoped to one job/file.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .gpu_worker import process_job


class WorkerStore:
    def __init__(self, api: httpx.Client, jid: str, lease: str, job: dict, *, allow_loopback=False):
        self.api, self.jid, self.job = api, jid, job
        self.headers = {"X-Worker-Lease": lease}
        self.allow_loopback = allow_loopback

    def _url(self, method, suffix):
        r = self.api.request(method, f"/{self.jid}/{suffix}", headers=self.headers)
        r.raise_for_status()
        url = r.json()["url"]
        parts = urlsplit(url)
        if parts.scheme != "https" and not (self.allow_loopback and parts.hostname in ("127.0.0.1","localhost")):
            raise ValueError("Worker file URL must use HTTPS")
        return url

    def get(self,key,local_path):
        if key != self.job["source_key"]:
            raise ValueError("Unscoped input object")
        path = Path(local_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET",self._url("GET","input"),timeout=120,follow_redirects=False) as r:
            r.raise_for_status()
            if r.status_code != 200:
                raise RuntimeError("Unexpected input response")
            with path.open("wb") as f:
                for part in r.iter_bytes():
                    f.write(part)
        if not path.stat().st_size:
            raise ValueError("Empty source")

    def put(self,key,local_path):
        prefix = "outputs/"+self.job["source_id"]+"/"
        if not key.startswith(prefix) or "/" in key[len(prefix):]:
            raise ValueError("Unscoped output object")
        path = Path(local_path)
        size = path.stat().st_size
        if not size:
            return # preview assets can be optional; required artifacts checked by server
        with path.open("rb") as f:
            r = httpx.put(self._url("POST","output/"+key[len(prefix):]),content=f,
                          headers={"Content-Length":str(size)},timeout=180,follow_redirects=False)
            r.raise_for_status()


def execute_claim(api, claim, root: Path, *, allow_loopback=False, processor=process_job):
    jid, lease, job = claim["id"],claim["lease"],claim["input"]
    if not jid.startswith("mini-") or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in jid):
        raise ValueError("Invalid job id")
    work = root / jid
    # Never re-render over a previous attempt. Local files survive uncertain delivery.
    headers = {"X-Worker-Lease":lease}
    try:
        work.mkdir(exist_ok=False)
        scoped = WorkerStore(api,jid,lease,job,allow_loopback=allow_loopback)
        for seq,chunk in enumerate(processor(job,scoped,work_dir=str(work))):
            # Event append is idempotent; retry a transient lost response once.
            for attempt in range(2):
                try:
                    r = api.post(f"/{jid}/event/{seq}",json=chunk,headers=headers)
                    r.raise_for_status()
                    break
                except httpx.TransportError:
                    if attempt: raise
            if chunk.get("type")=="result":
                (work/"delivered.json").write_text(json.dumps({"job_id":jid,"finished":time.time()}))
                # Retain only the receipt after an acknowledged delivery.
                for sub in ("in","out"):
                    shutil.rmtree(work/sub, ignore_errors=True)
                return True
        raise RuntimeError("Worker stream ended without a final result")
    except Exception:
        # No secrets, signed URLs, clips or potentially private source paths in logs.
        try:
            api.post(f"/{jid}/fail",headers=headers).raise_for_status()
        except Exception:
            pass
        return False


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--base",required=True)
    p.add_argument("--mount",required=True)
    p.add_argument("--work-dir",required=True)
    p.add_argument("--once",action="store_true")
    a=p.parse_args()
    token=os.environ.get("VARIMO_MINI_WORKER_TOKEN", "")
    if len(token)<32 or urlsplit(a.base).scheme!="https":
        raise SystemExit("HTTPS and a dedicated worker token are required")
    root=Path(a.work_dir).resolve()
    mount=Path(a.mount).resolve()
    if mount not in root.parents:
        raise SystemExit("Worker directory must be on the required volume")
    # A second launchd process cannot claim concurrently on this machine.
    lock_path=Path.home()/".varimo-mini-worker.lock"
    lock=lock_path.open("a")
    try:
        fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Local worker already running")
    with httpx.Client(base_url=a.base.rstrip("/")+"/api/mini-worker",timeout=45,
                      headers={"Authorization":"Bearer "+token},follow_redirects=False) as api:
        while True:
            if not os.path.ismount(mount) or shutil.disk_usage(mount).free<5*1024**3:
                if a.once: return
                time.sleep(30);continue
            root.mkdir(parents=True,exist_ok=True)
            try:
                r=api.post("/claim");r.raise_for_status();claim=r.json()
            except Exception:
                if a.once: raise SystemExit("Worker cannot reach authorized queue")
                time.sleep(30);continue
            if claim:
                ok=execute_claim(api,claim,root)
                print("Mac mini job " + ("delivered" if ok else "needs reconciliation"),flush=True)
            if a.once: return
            if not claim: time.sleep(10)


if __name__=="__main__":
    main()
