import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from variant_maker.server.cancel import CancelToken, JobCancelled
from variant_maker.server.mini_queue import MiniQueue, MiniQueueClient, mini_router

TOKEN = "t" * 48
AUTH = {"Authorization":"Bearer "+TOKEN}
PAYLOAD = {"input":{"source_key":"inputs/a/input.mp4","source_id":"a","count":1,"quality_mode":"fast"}}


class Store:
    def __init__(self): self.keys=set()
    def presign_get(self,key,expires): return "https://example.invalid/"+key
    def presign_put(self,key,expires): return "https://example.invalid/"+key
    def list_prefix(self,prefix): return [k for k in self.keys if k.startswith(prefix)]


def test_auth_claim_scope_completion_and_replay(tmp_path):
    q=MiniQueue(str(tmp_path));store=Store()
    app=FastAPI();app.include_router(mini_router(q,store,TOKEN));c=TestClient(app)
    base="/api/mini-worker"
    assert c.post(base+"/claim").status_code==401
    jid=q.submit(PAYLOAD);assert q.submit(PAYLOAD)==jid
    claim=c.post(base+"/claim",headers=AUTH).json();assert claim["id"]==jid
    assert c.post(base+"/claim",headers=AUTH).json() is None
    h={**AUTH,"X-Worker-Lease":claim["lease"]}
    assert c.get(f"{base}/{jid}/input",headers=AUTH).status_code==409
    assert c.get(f"{base}/{jid}/input",headers=h).json()["url"].endswith("inputs/a/input.mp4")
    assert c.post(f"{base}/{jid}/output/clip.mp4",headers=h).json()["url"].endswith("outputs/a/clip.mp4")
    assert c.post(f"{base}/{jid}/output/clip.exe",headers=h).status_code==400
    ev={"type":"progress","event":{"index":1,"state":"rendering"}}
    route=f"{base}/{jid}/event/0"
    assert c.post(route,headers=h,json=ev).status_code==200
    assert c.post(route,headers=h,json=ev).status_code==200
    result={"type":"result","manifest_key":"outputs/a/manifest.json","variants":[{"filename":"clip.mp4","key":"outputs/a/clip.mp4"}]}
    route=f"{base}/{jid}/event/1"
    assert c.post(route,headers=h,json=result).status_code==409
    store.keys.update({"outputs/a/manifest.json","outputs/a/clip.mp4"})
    assert c.post(route,headers=h,json=result).status_code==200
    assert c.post(route,headers=h,json=result).status_code==200
    assert list(MiniQueueClient(MiniQueue(str(tmp_path)),poll=0).stream_resume(jid))==[ev,result]
    assert c.get(f"{base}/{jid}/input",headers=h).status_code==409


def test_only_one_claim_and_no_blind_replay(tmp_path):
    q=MiniQueue(str(tmp_path)); a=q.submit(PAYLOAD)
    b=q.submit({"input":{**PAYLOAD["input"],"source_id":"b","source_key":"inputs/b/input.mp4"}})
    with ThreadPoolExecutor(max_workers=3) as pool:
        claims=list(pool.map(lambda _:q.claim(),range(3)))
    claimed=[x for x in claims if x is not None];assert len(claimed)==1
    assert claimed[0]["id"]==a
    q.fail(a,claimed[0]["lease"])
    assert q.submit(PAYLOAD)==a and q.get(a)["state"]=="failed"
    assert q.claim()["id"]==b


def test_cancel_keeps_terminal_state_and_does_not_replay(tmp_path):
    q=MiniQueue(str(tmp_path));jid=q.submit(PAYLOAD)
    c=CancelToken();c.cancel()
    with pytest.raises(JobCancelled):list(MiniQueueClient(q,poll=0).stream_resume(jid,c))
    assert q.get(jid)["state"]=="cancelled"
    assert q.claim() is None
    assert q.submit(PAYLOAD)==jid


def test_hq_rejected_without_silent_downgrade(tmp_path):
    q=MiniQueue(str(tmp_path))
    with pytest.raises(ValueError):q.submit({"input":{**PAYLOAD["input"],"quality_mode":"hq"}})


def test_fast_router_never_retries_on_existing_runner():
    from variant_maker.server.mini_queue import MiniFastRunner
    class Runner:
        def __init__(self,label,fail=False): self.label,self.fail=label,fail;self.calls=[]
        def run(self,*a,**k):
            self.calls.append(k)
            if self.fail: raise RuntimeError('failed')
            return self.label
        def resume_run(self,*a,**k):return self.label
    mini=Runner('mini',True);old=Runner('old');r=MiniFastRunner(mini,old)
    with pytest.raises(RuntimeError):r.run('x',quality_mode='fast')
    assert len(old.calls)==0
    assert r.run('x',quality_mode='hq')=='old'
    assert r.resume_run(runpod_job_id='mini-a')=='mini'
    assert r.resume_run(runpod_job_id='previous-runpod-id')=='old'
