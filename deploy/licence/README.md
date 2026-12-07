# Licence service

The seat authority. Active installations renew against it, so it must outlive
any Studio deploy. Keep it on its own service.

## Endpoints

| method | path | auth |
|---|---|---|
| GET | `/health` | none |
| GET | `/api/licence/pubkey` | none |
| POST | `/api/licence/activate` | licence key |
| POST | `/api/licence/renew` | licence key |
| POST | `/api/licence/stripe` | Stripe signature |
| POST | `/api/licence/issue` | `X-Admin-Token` |
| GET | `/api/licence/key/{id}` | `X-Admin-Token` |
| POST | `/api/licence/key/{id}/revoke` | `X-Admin-Token` |
| POST | `/api/licence/key/{id}/reset?seat_id=` | `X-Admin-Token` |

## Environment

- `VARIANT_LICENCE_DATA` — JSON store and the Ed25519 signing key. Mount a volume.
- `VARIANT_LICENCE_ADMIN_TOKEN` — mint/revoke/reset. **32+ characters**, checked at boot.
- `STRIPE_WEBHOOK_SECRET` — point Stripe at `/api/licence/stripe` with
  `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed` and
  `customer.subscription.deleted`.
- `STRIPE_PRICE_SOLO` / `_CREATOR` / `_STUDIO` / `_AGENCY` — price IDs. A checkout
  whose price is not listed is refused rather than defaulting to Agency.
- `VARIANT_LICENCE_INIT=1` on **first boot only**. Without it the service refuses
  to start when `lease-key.pem` is missing, instead of minting a key that
  invalidates every lease already in the wild.

`lease-key.pem` is created on first boot. **Back it up, and keep it out of the
same volume if you can** (a mounted secret is better). Losing it strands every
lease: the app pins the public key.

`/health` returns the first 16 hex of the public key fingerprint and the licence
count. Pin both in monitoring so a fresh volume cannot masquerade as healthy.

## Wiring the app to it

Ship the same public key and the URL:

1. copy the public key into `VARIMO_LEASE_KEYS` at build time
2. set `VARIMO_LICENCE_SERVER` to the service URL

Both are baked into `Varimo.app/Contents/Info.plist`. When the URL is set, the
app activates and renews here and never consults its own empty database.

## Known limits

- **One instance only.** The store is a JSON file on one volume; two machines get
  two stores and two keys.
- Backups restore revoked seats to life. After a restore, replay Stripe events
  from the backup time; clients re-activate themselves on a 409.
- Key rotation is not wired. Ship the next public key in an app build before the
  server starts signing with it.

## Guarding against abuse

`activate` is unauthenticated by design — the key is the credential. Rate-limit
it per IP and per key at the edge; a leaked key can otherwise fill every seat.
