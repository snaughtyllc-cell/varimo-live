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
