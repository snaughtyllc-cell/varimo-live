# Varimo product direction — notes, 2026-12-05

Captured while the distinctness work finished. Nothing here is built; this is a
record so the decisions are not lost.

## Positioning

TikFusion ships an image spoofer, a video spoofer, and a beta phone farm where
you connect your own phones over the cloud. Those are all manual tools: it gives
you the levers and leaves the operating to you.

Varimo's wedge is the opposite. It is already the thing that runs without being
driven — drop into Drive and the pack is made. A release should widen that gap,
not close it:

- Optimised for agencies running volume, not for one-offs.
- Optimised for scale and operating, not for a panel of sliders.
- Anything TikFusion makes you do by hand should be a workflow here.

## Distribution: download first, cloud optional

The previous launch was cloud-hosted and the hosting cost sat with us. The next
one should be software people install and run locally, with cloud GPU as an
opt-in extra for people who want more throughput. That moves the floor cost off
us, makes the price competitive against a hosted competitor, and keeps the
local-first story true.

Cloud stays a sold upgrade, never the default, and never a prerequisite for the
basic job.

## Provider plugins rather than provider lock-in

An operator wants different generation for different accounts — safer content
for some clients, NSFW for others, motion control for others again. No single
provider is best at all of it, and Higgsfield and Venice differ on exactly the
axis an agency cares about.

Shape: a provider layer inside Varimo with bring-your-own-key per provider, so
one pack can route different variants or different clients to different
services. Venice and Higgsfield are the first two plugs. The layer, not either
vendor, is the product.

## Posting and analytics partnership — uploadpost.com

TikFusion does no posting and no analytics. That is the largest functional gap
between the two and the cheapest one to close with a partnership instead of a
build.

Sketch, to negotiate:

- Bundle slot-based posting with Varimo so the customer pays one bill and the
  accounts connect inside our product.
- Two connection paths: the customer's own uploadpost credentials, or a pooled
  arrangement through us.
- Price sits inside the Varimo package so it reads as a bundle, with the slot
  price set where it needs to be for people to actually take it.
- Their insights and pull-back data feed the same view as the packs, so the
  loop is generate -> post -> measure inside one tool.

Open questions for them: revenue share on pooled slots, whether their API covers
insights as well as posting, per-platform rate limits, and whether they will
white-label inside our UI.

## What has to be true before any of this ships

1. The distinctness floor holds on fresh sources, not just the tuning source.
2. A local install runs on a clean Mac without our notes.
3. Pricing covers Fast COGS at the low end so the opt-in cloud never loses money.

## Tiers, seats and credits — decided 2026-12-05

Resolves the pricing question. The rule underneath all of it: **meter what we
pay for, never what the customer's own machine does.**

### What is metered and what is not

| cost | who pays | metered? |
|---|---|---|
| Local CPU render | nobody, it is their hardware | no |
| Local GPU / neural ops | nobody, it is their hardware | no |
| Our cloud CPU/GPU render | us | yes, prepaid credits |
| AI generation (Venice, Higgsfield, image/video) | us | yes, prepaid credits |
| Posting slots (uploadpost) | us | yes, pass-through |

Billing local machine time is the mistake to avoid. It reads as unfair, it is a
support argument, and it does not track our actual cost. Seats and pack volume
carry the local tier instead.

### Tiers

| tier | price | includes |
|---|---|---|
| Solo | $39-49/mo | 1 seat, local renders, capped packs/day, no credits |
| Agency | $149-199/mo | 5 seats, local renders, unlimited packs, workflows, client separation, VA handoff |
| Cloud | prepaid credits | cloud render minutes, sold on top of either tier |
| AI | BYO key free, or prepaid credits | generation through the provider layer |

- Solo undercuts TikFusion by roughly 4x for one operator and costs almost
  nothing to serve. It is the tier that makes the middle of the market work.
- Agency keeps TikFusion's price because it is the tier agencies will pay, and
  it is where seats, clients and volume actually matter.
- Cloud and AI never expire into the base price. They are bought when needed, so
  a quiet month costs the customer their subscription only.

### Seats

TikFusion's five-seat hardware lock is the model to copy. Concretely:

- A seat is one activated machine, bound to a stable hardware fingerprint.
- Activation is a signed token checked at start, with an offline grace window so
  a working machine keeps working while offline.
- Deactivating a seat is self-serve from the account page, so a dead laptop does
  not need support.
- Exceeding the seat count prompts an upgrade, not a hard stop mid-render.

Seat binding stops casual sharing. It does not stop a determined person reading
the Python. Server-side rendering of the expensive ops is the later answer to
that; seats are enough for launch.

### Credit rules

- Credits are prepaid, non-refundable, and bought in packs.
- Every cloud or AI action shows its price before it runs, and the estimated
  cost is written to the job record.
- A job that fails on our side is refunded automatically. A job the customer
  cancels after it started is not.
- Bring-your-own-key generation costs no credits; only managed keys do.
- Credits never expire while the subscription is active. On cancel, they stay
  redeemable for 90 days.

### Why this beats both competitors

TikFusion has one price and one audience because it has no free-cost path.
Buzzfy has no expensive path because it never renders. A local-first product can
have both: a cheap tier that costs us nothing to serve, an agency tier priced
like the incumbent, and usage sold on top where the real marginal cost is.

## Build order — 2026-12-05

Locked so the next actions are unambiguous. Front door before polish:

1. **MCP server** (`docs/specs/2026-12-05-mcp-server.md`). Smallest real front
   door, proves the API is complete, demoable while the installer is unfinished.
2. **Local single-user launch** — `variant-launch` (built 2026-12-05): starts
   the API and UI on loopback, seeds a local admin, signs a one-use grant and
   opens the browser already signed in. Second run reuses everything.
   Limits to know: the API port is fixed at 8000 because Next bakes the proxy
   target at build time; the UI needs a build on first run and after any web
   change; because `VARIANT_AUTH_ADMIN_EMAIL` is set, this path needs an
   internet connection to load the Google fonts in `layout.tsx` (the engine
   itself does not).
3. **Sign, notarise, installer.**
4. **Seats and activation** against the rule in the tiers section.
5. **Canary the engine change** to the live system, old path one config away.
6. **Clean-install on a Mac that is not this one.**

The provider layer and the uploadpost partnership come after step 6. Nothing in
1-6 depends on either.
