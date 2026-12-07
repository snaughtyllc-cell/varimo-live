/**
 * Complete Studio information architecture.
 *
 * The v1 README only listed Studio / Gallery / variant panel / Diagnostics.
 * Redesigns must start from this list — every shipped tab and who sees it.
 *
 * TopNav PRIMARY comes from `tab: "primary"`. Role extras use `tab: "extra"`.
 */

export type NavAudience = "everyone" | "owner" | "admin";
export type NavTab = "primary" | "extra" | "none";

export type StudioDestination = {
  href: string;
  label: string;
  short?: string;
  audience: NavAudience;
  tab: NavTab;
  summary: string;
};

export const STUDIO_DESTINATIONS: readonly StudioDestination[] = [
  { href: "/", label: "Home", audience: "everyone", tab: "none", summary: "Public landing page, pricing, and creator waitlist." },
  { href: "/landing", label: "For agencies", audience: "everyone", tab: "none", summary: "Public Agency landing page, product proof, and live pricing." },
  {
    href: "/studio",
    label: "Studio",
    audience: "everyone",
    tab: "primary",
    summary:
      "Generate: drop files or pick from Drive, set copies, Fast, optional Reconstruct first (HQ), captions, output folder, Advanced, live queue.",
  },
  {
    href: "/gallery",
    label: "Gallery",
    audience: "everyone",
    tab: "primary",
    summary:
      "7-day packs by source. Folders at the top to label clients, then the pack list. Thumbs, uniqueness, Send to Drive, Sent/Flagged chips, variant sheet.",
  },
  {
    href: "/drops",
    label: "Drops",
    audience: "everyone",
    tab: "primary",
    summary:
      "Drive-sent packs this week. Unlabeled = pass. Flagged / duplicate rejected = miss.",
  },
  {
    href: "/workflows",
    label: "Workflows",
    short: "Flows",
    audience: "everyone",
    tab: "primary",
    summary:
      "Watch folder auto-poll, inbox-to-output Drive folders, optional Reconstruct first (HQ), cancel a live pack.",
  },
  {
    href: "/settings/drive",
    label: "Drive",
    audience: "everyone",
    tab: "primary",
    summary:
      "Share the varimo Drive email with a folder, paste the link, captions, Drop Ledger, Instagram testers, password.",
  },
  {
    href: "/how-to",
    label: "How to",
    audience: "everyone",
    tab: "extra",
    summary: "Best practices: generating packs, Drive automation, and posting Trial Reels.",
  },
  {
    href: "/team",
    label: "Team",
    audience: "owner",
    tab: "extra",
    summary: "Agency owner invites VAs into this studio. Solo creators cannot invite.",
  },
  {
    href: "/activate",
    label: "Activation",
    audience: "everyone",
    tab: "extra",
    summary: "Paste a licence key to bind this Mac to a seat; reset an old Mac from Team.",
  },
  {
    href: "/analytics",
    label: "Analytics",
    audience: "owner",
    tab: "extra",
    summary:
      "Owner-only Instagram Insights: ranked originals, Sync views onto packs, Unmatched Reels tab.",
  },
  {
    href: "/admin",
    label: "Admin",
    audience: "admin",
    tab: "extra",
    summary: "Site admin: workspaces, join/new-workspace invites, view-as.",
  },
  {
    href: "/diagnostics",
    label: "Diagnostics",
    audience: "admin",
    tab: "extra",
    summary: "Failed encodes (uniqueness miss / corrupt / best_effort). Operators never use this.",
  },
  {
    href: "/login",
    label: "Login",
    audience: "everyone",
    tab: "none",
    summary: "Email + password after a paid checkout or an invite. No app tabs on this page.",
  },
  {
    href: "/pricing",
    label: "Pricing",
    audience: "everyone",
    tab: "none",
    summary: "Agency subscription checkout. Stripe paywall; webhook invites the payer. No app tabs.",
  },
  {
    href: "/sso/hq",
    label: "HQ sign-in",
    audience: "everyone",
    tab: "none",
    summary: "Hidden HQ handoff. Reads a fragment token and signs into an existing account. No app tabs.",
  },
] as const;

/** Phone bottom bar + desktop primary row. */
export const PRIMARY_TABS = STUDIO_DESTINATIONS.filter((d) => d.tab === "primary");

/** How to / Team / Analytics / Admin / Diagnostics — role-gated in TopNav. */
export const EXTRA_TABS = STUDIO_DESTINATIONS.filter((d) => d.tab === "extra");

/** Surfaces that are not top-level tabs but must be in any redesign. */
export const STUDIO_NESTED_SURFACES = [
  {
    name: "Gallery folders",
    opens_from: "/gallery",
    summary: "Folder chips at the top of Gallery. Label packs like Drive folders; they stay in this studio.",
  },
  {
    name: "Variant sheet",
    opens_from: "/gallery",
    summary: "Compare slider, scrub, quality, uniqueness, platform flag, post URL, download.",
  },
  {
    name: "Send to Drive",
    opens_from: "/gallery",
    summary: "Pick destination + caption folder; split a pack across folders.",
  },
  {
    name: "Drive picker",
    opens_from: "/studio",
    summary: "Import source files from a saved Drive destination.",
  },
  {
    name: "Output folder",
    opens_from: "/studio",
    summary: "Pick a connected Drive folder so the pack uploads when Generate finishes. Don't send keeps Gallery Send to Drive.",
  },
  {
    name: "Watch progress",
    opens_from: "/studio and /workflows",
    summary: "Live job tiles, cancel, re-attach after reload.",
  },
  {
    name: "Analytics pack sheet",
    opens_from: "/analytics",
    summary: "Tap a ranked original for pack totals, trial-reel Insights per @handle, and tracked Reels.",
  },
  {
    name: "Analytics unmatched picker",
    opens_from: "/analytics",
    summary: "Unmatched Reels tab. Pick a Gallery pack, then link the Reel you posted. Older pre-Varimo posts stay here.",
  },
] as const;
