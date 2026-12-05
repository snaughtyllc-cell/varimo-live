# Competitor: Buzzfy — 2026-12-05

Captured from buzzfy.co and their public Instagram (@buzzfy.co). Read-only.
Read the TikFusion file beside this one: they are different products and the
difference matters more than the similarity.

## What they are

- **Buzzfy is not a spoofer.** It does not duplicate a video into near-copies to
  beat a duplicate detector. It re-edits a creator's *own* winning reels and
  posts them as **Instagram trial reels** — Instagram's own format that shows a
  reel to people who do not follow you yet — then measures them for 1, 3 and 7
  days and re-edits the ones that win.
- Positioning: "Instagram growth from the reels you already made." "Your next
  reel, without filming it." For solo creators, 1K-20K followers, not agencies.
- Instagram's official API and OAuth. "We never see your password."
- 43,728 followers, 55 posts. Heavy Meta ad spend.
- Founded around trial reels, so the product is built on a platform feature
  rather than on beating a fingerprint.

## Pricing (public, December 2026)

Free trial, then:

| plan | price | reels/day | extras |
|---|---|---|---|
| Standard | $19/mo | 3 | all edit types |
| Pro | $29/mo | 4 | creator analytics |
| MAX | $39/mo | 6 | virality score, comment-to-DM, community inbox |

That is 5-10x cheaper than TikFusion's EUR 199. They are not competing on
spoofing strength; they are competing on price and on being finished.

## The four edits

1. A new opening — the strongest line moved to the front.
2. Subtitles — only when there is speech and no existing text.
3. A fresh background — the reel scaled down onto a new background "so it is
   new to Instagram, not the same post again".
4. A reply sticker — a comment written for the video, giving readers a reason
   to stay.

Edit 3 is the overlap with Varimo: **a re-frame onto a background is their
distinctness mechanism.** It is coarse. It changes framing once, at the edges,
and does not touch the fingerprint inside the frame the way Varimo's crop,
tilt, warp, colour, grain and retime stack does.

## Their AI layer — the part worth copying hardest

- Public **MCP server**. Their own docs list Claude, ChatGPT, Claude Code, Codex,
  Cursor and Grok as clients.
- A free workflow library, each with the prompt published: audit an account,
  find what goes viral in a niche, check a reel before posting, find the best
  time to post, analyse comments, answer comments and DMs, move comment-to-DM
  automations across, find a brand voice, break down a viral account's format.
- Their pitch is "use it from your AI app", not "open our dashboard". The app is
  the backend and the MCP server is the front door.

## Marketing method

- Every claim is a measured number with the denominator attached: "531,037
  reels studied, from 7,416 creators", "19 in 100 edits beat the creator's usual
  reel, on accounts with 1K-20K followers", "33,148 edits for 3,968 creators".
- They publish the loser's number too ("most edits are quiet: a few hundred
  views or fewer"), which is why the rest reads as credible.
- Educational content that teaches a tactic and then shows the product doing it.
  Comment-a-word lead capture. Named-feature launches (Virality Score, Avatar).

## Where they are weak

- **Only Instagram.** No TikTok, no multi-platform, no Drive ingestion.
- **No agency layer** — no seats, no team, no client separation, no VA handoff.
- **Trial reels are the whole product**, so they inherit whatever Instagram does
  to that format.
- **The re-edit is shallow.** New opening, subtitles, background, sticker. No
  per-frame fingerprint work, no audio work, no resolution or fps variation.
- **No bulk.** It is one creator's account at a time.

## Against TikFusion

| | TikFusion | Buzzfy | Varimo |
|---|---|---|---|
| Core job | duplicate a video N ways so platforms treat each as new | re-edit your own winners and repost them to strangers | duplicate with a measured distinctness floor, at agency scale |
| Price | EUR 199/mo | $19-39/mo | not set |
| Audience | agencies, OFM | solo creators | agencies |
| Posting | no | yes, native | not built |
| Analytics | no | yes, from Instagram | not built |
| AI surface | none | MCP server, published workflows | not built |
| Distinctness depth | strength slider over FFmpeg | 4 coarse edits | 5 sources, worst-pair floor 18-20 |

TikFusion sells levers, Buzzfy sells outcome, Varimo currently sells neither
because it has no front door.

## What to take

1. **The measured-claim format.** Every number with its sample size. This is the
   single most copyable thing they do and it costs nothing.
2. **The MCP server as a front door.** An operator's own Claude or Codex can
   drive Varimo. It fits the provider-layer plan and it is a weekend of work
   compared with a desktop app.
3. **Posting and analytics in the loop.** They proved creators will pay for
   generate-post-measure as one thing. That is the uploadpost argument in the
   product-direction file, and Buzzfy is the evidence for it.
4. **The step-by-step explainer page.** Each edit shown with its reason, plus
   what happens after day 7. Trust through specificity.

## What not to take

- The $19 price point. Varimo runs real CPU minutes and, at agency volume, a $19
  seat does not cover it.
- Instagram-only. Agencies need TikTok and multi-platform.
- The shallow edit. Framing a reel on a background is a weaker claim than what
  the engine already measures.

## The real lesson

They are growing because they are **finished and legible**, not because the
technology is better. Varimo's engine is deeper and would lose a head-to-head on
packaging, posting and explainability today. The fastest way to be competitive
is not more fingerprint work — it is a front door, posting, and claims with
numbers behind them.
