"""Varimo MCP server.

Thin adapter: every tool maps to an existing HTTP route. If a tool needs logic
the API lacks, the API gets it first so the dashboard and the agent agree.
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from .client import Api, ApiError

from variant_maker.uniqueness import TARGET_BITS as FLOOR_BITS  # engine pass line, one number
CONFIRM_OVER = 20
_TOKEN_ENV = "VARIANT_MCP_CONFIRM"


def _dump(value: Any) -> str:
    return json.dumps(value, indent=1, sort_keys=False, default=str)


def _floor(scores: list[float]) -> dict:
    if not scores:
        return {"n": 0, "min": None, "median": None, "under_floor": 0}
    ordered = sorted(scores)
    return {
        "n": len(ordered),
        "min": ordered[0],
        "p10": ordered[max(0, len(ordered) // 10 - 1)],
        "median": ordered[len(ordered) // 2],
        "max": ordered[-1],
        "under_floor": sum(1 for s in ordered if s < FLOOR_BITS),
    }


def build(api: Api | None = None) -> MCPServer:
    api = api or Api()
    server = MCPServer(
        name="varimo",
        title="Varimo",
        description="Make and check video packs on a local Varimo.",
        instructions=(
            "Read a source first. Judge a pack by its worst pair, never its average. "
            f"Anything under {FLOOR_BITS} bits needs a retry. Local CPU is free of charge."
        ),
    )

    # ---------- read-only ----------

    @server.tool()
    def list_sources(limit: int = 20) -> str:
        """Recent packs in the gallery, newest first. Read-only."""
        rows = api.get("/api/gallery")
        out = []
        for s in (rows or [])[: max(1, min(200, limit))]:
            bits = [v.get("uniqueness") for v in s.get("variants", []) if v.get("uniqueness") is not None]
            out.append({
                "source_id": s["source_id"],
                "filename": s.get("filename"),
                "requested": s.get("requested"),
                "delivered": s.get("delivered"),
                "failed": s.get("failed"),
                "worst_copy_bits": min(bits) if bits else None,
                "created_utc": s.get("created_utc"),
                "job_id": s.get("job_id"),
            })
        return _dump(out)

    def _source(source_id: str) -> dict:
        rows = api.get("/api/gallery")
        found = next((r for r in rows or [] if r.get("source_id") == source_id), None)
        if found is None:
            raise ApiError(404, f"source {source_id} not in the gallery")
        return found

    @server.tool()
    def get_source(source_id: str) -> str:
        """One source with every copy and its scores. Read-only."""
        return _dump(_source(source_id))

    @server.tool()
    def job_status(job_id: str) -> str:
        """Job state and per-source progress. Read-only."""
        return _dump(api.get(f"/api/jobs/{job_id}"))

    @server.tool()
    def score_source(source_id: str) -> str:
        """Score a finished pack the way the engine does: worst copy-pair first.

        Uses the recorded per-copy bits (vs source and vs peers). Reports the
        floor, every pair under it, and a ship verdict. Read-only.
        """
        s = _source(source_id)
        variants = [v for v in s.get("variants", []) if v.get("status") in
                    ("ok", "best_effort", "peer_fail")]
        vs_pairs = [v["quality"]["bits"] for v in variants
                    if (v.get("quality") or {}).get("bits") is not None]
        peer_mins = [v["quality"]["min_bits_vs_peers"] for v in variants
                     if (v.get("quality") or {}).get("min_bits_vs_peers") is not None]
        weak = [
            {
                "index": v["index"],
                "bits_vs_source": (v.get("quality") or {}).get("bits"),
                "weakest_peer_bits": (v.get("quality") or {}).get("min_bits_vs_peers"),
                "status": v["status"],
                "escalated": v.get("escalated", False),
            }
            for v in variants
            if ((v.get("quality") or {}).get("min_bits_vs_peers") or 99) < FLOOR_BITS
            or ((v.get("quality") or {}).get("bits") or 99) < FLOOR_BITS
        ]
        floor_reading = min(peer_mins) if peer_mins else None
        return _dump({
            "source_id": source_id,
            "delivered": s.get("delivered"),
            "requested": s.get("requested"),
            "copy_vs_source": _floor(vs_pairs),
            "weakest_peer_bits": floor_reading,
            "floor_target": FLOOR_BITS,
            "ship": bool(variants) and len(variants) >= (s.get("requested") or 0)
                    and (floor_reading is None or floor_reading >= FLOOR_BITS),
            "retry": weak,
        })

    @server.tool()
    def instagram_analytics() -> str:
        """Connected Instagram insights. Read-only."""
        return _dump(api.get("/api/instagram/analytics"))

    @server.tool()
    def list_workflows() -> str:
        """Saved Drive-in/out workflows. Read-only."""
        return _dump(api.get("/api/workflows"))

    @server.tool()
    def drive_status() -> str:
        """Whether Drive is connected and which account. Read-only."""
        return _dump(api.get("/api/drive/status"))

    # ---------- mutating ----------

    def _confirm_gate(count: int, token: str | None) -> dict:
        needs = count > CONFIRM_OVER
        return {
            "requires_confirm": needs and not (token or "").strip(),
            "count": count,
            "why": f"more than {CONFIRM_OVER} copies runs long" if needs else "",
        }

    @server.tool()
    def make_pack(source_id: str, count: int = 10, confirm_token: str = "") -> str:
        """Top up an existing source with `count` new copies. Returns a job id.

        The regenerate route carries no caption switch, so this does not caption
        (Drive and upload packs do). Above 20 copies the first call returns
        `requires_confirm`; call again with confirm_token to start it.
        """
        gate = _confirm_gate(count, confirm_token)
        if gate["requires_confirm"]:
            return _dump({"started": False, **gate})
        created = api.post(f"/api/sources/{source_id}/regenerate", data={"n": str(count)})
        return _dump({"started": True, "job_id": created.get("job_id"), "source": created})

    @server.tool()
    def make_pack_from_drive(
        destination_id: str,
        file_ids: list[str],
        count: int = 10,
        generate_captions: bool = False,
        confirm_token: str = "",
    ) -> str:
        """Queue a pack straight from Drive files. Returns a job id."""
        gate = _confirm_gate(count * max(1, len(file_ids)), confirm_token)
        if gate["requires_confirm"]:
            return _dump({"started": False, **gate})
        job = api.post("/api/jobs/from-drive", json={
            "destination_id": destination_id,
            "file_ids": file_ids,
            "count": count,
            "quality_mode": "fast",
            "generate_captions": generate_captions,
        })
        return _dump({"started": True, **job})

    @server.tool()
    def make_pack_from_upload(
        filename: str,
        content_b64: str,
        count: int = 10,
        confirm_token: str = "",
    ) -> str:
        """Upload one base64 clip and queue a pack from it."""
        gate = _confirm_gate(count, confirm_token)
        if gate["requires_confirm"]:
            return _dump({"started": False, **gate})
        data = base64.b64decode(content_b64)
        init = api.post("/api/uploads", data={"filename": filename, "size": str(len(data))})
        with api._client() as c:
            r = c.put(f"/api/uploads/{init['upload_id']}", params={"offset": 0},
                      content=data)
            if r.status_code >= 400:
                raise ApiError(r.status_code, r.text[:400])
        job = api.post("/api/jobs/from-uploads", data={
            "upload_ids": init["upload_id"], "count": str(count), "quality_mode": "fast",
        })
        return _dump({"started": True, **job})

    @server.tool()
    def regenerate_source(source_id: str, count: int = 10) -> str:
        """Redraw a whole pack for one source."""
        return _dump(api.post(f"/api/sources/{source_id}/regenerate", data={"n": str(count)}))

    @server.tool()
    def retry_copy(source_id: str) -> str:
        """Redraw only the weakest copy of a source."""
        return _dump(api.post(f"/api/sources/{source_id}/retry-copy"))

    @server.tool()
    def run_workflow(workflow_id: str) -> str:
        """Run a saved workflow."""
        return _dump(api.post(f"/api/workflows/{workflow_id}/run"))

    @server.tool()
    def set_caption(source_id: str, index: int, caption: str) -> str:
        """Replace one copy's caption."""
        return _dump(api.post(f"/api/variants/{source_id}/{index}/caption",
                              json={"caption": caption}))

    @server.tool()
    def mark_posted(source_id: str, index: int, post_url: str) -> str:
        """Record where a copy was posted."""
        return _dump(api.post(f"/api/variants/{source_id}/{index}/post-url",
                              json={"url": post_url}))

    # ---------- resources ----------

    @server.resource("varimo://source/{source_id}/report")
    def source_report(source_id: str) -> str:
        """The source's score report without a tool round-trip."""
        return score_source(source_id)

    @server.resource("varimo://job/{job_id}")
    def job_resource(job_id: str) -> str:
        return _dump(api.get(f"/api/jobs/{job_id}"))

    # ---------- prompts ----------

    @server.prompt()
    def audit_pack(source_id: str) -> str:
        """Check one pack before it posts and name every weak pair."""
        return (
            f"Call score_source for {source_id}. Judge by the worst pair, not the "
            "average. List every pair under 18, then say ship or retry. If the floor "
            "misses, call retry_copy once per weak copy and re-score."
        )

    @server.prompt()
    def pick_and_caption(count: int = 3) -> str:
        """Choose the strongest copies and write captions."""
        return (
            f"List recent packs, pick the {count} strongest copies across them by "
            "their weakest peer bits, and write one caption each. Never pick a copy "
            "under 18 bits without saying why."
        )

    return server


def main() -> None:
    transport: Literal["stdio", "streamable-http"] = os.environ.get(
        "VARIANT_MCP_TRANSPORT", "stdio",
    ).strip() or "stdio"
    build().run(transport)


if __name__ == "__main__":
    main()
