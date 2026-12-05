# Spec — MCP server for Varimo

Status: built 2026-12-05 on `feat/varimo-distinctness`. `variant_mcp/`,
`variant-mcp`, `variant-mcp-token`, stdio and `mcp` extra. Not yet promoted to
the live engine. Target: first tool callable from Claude Desktop, Codex and
Cursor against a local Varimo.

**Built notes.** The bearer grant already existed for HQ; it now opens every
`/api/*` route, which is what let a machine client read the gallery at all. A
mint prunes expired rows and caps at 28 so HQ's 32-row config limit is never
crossed; plaintext lands in a 0600 file, digests in the environment. `score_source`
reports the recorded per-copy bits and judges by the worst pair at an 18 floor.
`make_pack` (regenerate) has no caption switch, so it does not caption;
Drive and upload packs do.

## Why

Buzzfy ships a public MCP server and lists Claude, ChatGPT, Claude Code, Codex,
Cursor and Grok as clients. Their front door is the customer's own AI app, not a
dashboard. It is the cheapest credible front door we can build and it fits the
provider-layer plan.

The rule: **the MCP server is a thin adapter over the existing HTTP API.** No
business logic in it. If a tool needs logic the API does not have, the API gets
it first so the dashboard and the agent see the same thing.

## Shape

A separate package, `variant_mcp/`, with `mcp` as an optional dependency so the
core install stays light.

- Transport: stdio for desktop clients, HTTP/SSE for the hosted case.
- Auth: a local token minted by `variant-server`, sent as a bearer header. Never
  a long-lived secret in a config file the customer edits by hand.
- Scope: the token carries the workspace, so a VA's agent sees only their
  client's sources.
- Every mutating tool is dry-runnable and reports its estimated cost in credits
  before it runs.

## Tools

Read-only, safe by default:

| tool | API |
|---|---|
| `list_sources` | `GET /api/gallery` |
| `get_source` | `GET /api/sources/{id}` + `/api/variants/...` |
| `job_status` | `GET /api/jobs/{id}` |
| `score_source` | `GET /api/diagnostics` scoped to a source |
| `instagram_analytics` | `GET /api/instagram/analytics` |
| `list_workflows` | `GET /api/workflows` |
| `drive_status` | `GET /api/drive/status` |

Mutating, all returning a job id:

| tool | API |
|---|---|
| `make_pack` | `POST /api/jobs` (with `count`, `preset`, `platform`) |
| `make_pack_from_drive` | `POST /api/jobs/from-drive` |
| `make_pack_from_upload` | `POST /api/uploads` then `/api/jobs/from-uploads` |
| `regenerate_source` | `POST /api/sources/{id}/regenerate` |
| `retry_copy` | `POST /api/sources/{id}/retry-copy` |
| `run_workflow` | `POST /api/workflows/{id}/run` |
| `set_caption` | `POST /api/variants/{id}/{i}/caption` |
| `mark_posted` | `POST /api/variants/{id}/{i}/post-url` |

Explicitly **not** exposed: billing, seat management, OAuth connect flows. Those
need a browser and belong in the app.

## Resources

Expose the manifest and the per-source score report as MCP resources, so an
agent can read `varimo://source/{id}/report` without a tool round-trip. This is
what makes "check my last pack" natural in a chat.

## Prompt templates

The free workflow library is the leverage. Ship prompts, not just tools:

1. Audit a client account.
2. Check this pack before it posts — reads the score report, names every pair
   under the floor and why.
3. Pick the best three from this pack and write captions.
4. Compare this pack's floor against last month's.
5. Break down a competitor account's format.

Each is a template with the tool calls already sequenced. The customer's AI
fills the specifics.

## Safety

- Mutating tools require a confirm token on the second call when `count > 20` or
  estimated credits exceed a threshold.
- Pack creation is idempotent per `(source, seed)` so a retried tool call cannot
  double-render.
- The server refuses to write outside the workspace root.
- Every tool call is logged with the token's workspace and the credit estimate.

## Acceptance

- Claude Desktop and Codex both complete the full loop: upload, make a pack,
  read the floor, retry the weak copy, mark it posted.
- The dashboard shows the same job the agent created, with the agent noted as
  the origin.
- A token scoped to one workspace cannot read another's sources.
- Killing the MCP server mid-job leaves the job running in the API.

## Order

Do this **before** the desktop shell. It is smaller, it proves the API is
complete enough to be driven, and it gives you something to demo while the
installer work is still underway.
