# Mac mini outbound runner (staged)

- Railway stays the authenticated Studio control plane; its persistent `/data` volume
  stores queue records and events. The Mac mini makes HTTPS requests to Studio; it
  requires no public inbound listener or R2 access key.
- `VARIMO_MINI_WORKER_TOKEN` is a dedicated random 32+ character credential.
  Configure the same secret on the mini and Railway; never commit or print it.
  A blank `VARIMO_MINI_WORKSPACES` enables only the private canary interface, not
  routing of normal user jobs. A nonempty exact workspace allowlist routes Fast
  requests to the mini; HQ and all other tenants remain on their current runner.
- Keep the existing RunPod runner configured. Do not change `VARIANT_RUNNER` globally
  for the initial pilot. No automatic fallback from an uncertain mini job to a different
  renderer. Existing RunPod IDs resume on the existing runner.
- Worker uses the upgraded installed engine. Run on the Mac mini with the correct
  mounted external drive and at least 5 GiB free. One process claims one job at a time.
  If the disk is missing, it waits without claiming. A lost claim is deliberately not
  auto-rendered again; reconcile output keys, then decide whether to retry. This is
  a fail-closed safety behavior, not automatic recovery after indefinite disconnect.
- Worker receives time-limited input GET and output PUT URLs for each job, never the
  R2 access key. Final receipt requires all expected files and manifest in R2; the
  normal Studio download path remains responsible for copying/serving them.
- The first supported quality is Fast. HQ stays on the prior runner until tested
  with the same quality settings and output checks. A full retirement is a later step.

## Cutover gates

1. Verify current production commit and job-state counts; no active or uncertain jobs.
2. Deploy the code with a dedicated token and **empty** workspace allowlist; confirm
   `/api/health`, previous auth and existing rendering unchanged. Check unauthorized
   worker route returns 401. A token-authenticated worker heartbeat must appear.
3. Enqueue one synthetic Fast test directly on the canary queue, check worker receipt,
   verify stored MP4 decodes, and confirm retained queue status is `done`. No live media.
4. Only after this and verified local storage/worker restart, add the exact authorized
   workspace ID to the allowlist. Recheck no active jobs and make a second authenticated
   Studio upload/render/download test. If failing, clear the allowlist; do not replay
   uncertain jobs or delete R2 objects.
5. Do not remove cloud/RunPod resources until a representative volume/quality test and
   VA workflow confirmation. Remove the worker token and stop launchd to disable the
   unused pilot. Existing files and queue records are retained for reconciliation.
