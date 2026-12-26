# Running the portal

React and TypeScript frontend, FastAPI backend, and the bot's MongoDB database. The proxy sends `/auth` and `/auth/*` of `app.21id.uz` to [auth-api](https://github.com/21id/auth-api), `/api/*` to this API and everything else to the frontend.

For a production release follow [ops/deploy](../ops/deploy/README.md).

## Set up

1. Install Python 3.14, uv and Node 24. Run `uv sync --locked`, then `cd frontend && npm ci`.
2. Copy `.env.example` to `.env`. Set Mongo, Hydra's **private** admin address and the private S3 bucket. The S3 key needs only GetObject, PutObject and DeleteObject under `profiles/`; turn public access to the bucket off.
3. On a trusted computer run `uv run python -m web21.keys` and enter the bot token. It writes `.telegram.env`; the API itself never needs the token. Run it again whenever the token changes: [key rotation](key-rotation.md).
4. Use the bot's database, as a replica set or sharded cluster (transactions). Apply the bot migrations first. Indexes are created at startup.
5. Run `uv run uvicorn web21.main:app --no-access-log` and `cd frontend && npm run dev`. Real Telegram sign-in needs HTTPS and a domain registered in BotFather.
6. In Docker, attach Hydra and auth-api (port 8000) to the external network `21id`, and run `docker network create 21id-internal` for the [mini-app host](mini-apps.md#runtime-api). Then `docker compose up -d --build`. End TLS in front of `127.0.0.1:8080`, keep the original path and limit requests by the real client address.

Redis, SMTP with STARTTLS and `OTP_KEY` (a separate secret of at least 32 characters, the same on every replica) are needed for email codes. Hydra needs PKCE enforcement and public and pairwise subjects: [auth-api deployment](https://github.com/21id/auth-api/blob/main/docs/deployment.md).

## Mongo permissions

Give the portal rights on named collections, not on `web_*`. The bot and auth-api use their own users. [Issuance](issuance-and-apps.md#narrow-access-and-key-handling) and [community features](community-features.md#narrow-mongo-privileges) list theirs.

| Actions | Collections |
| --- | --- |
| Read, write, and `createIndex` | Existing portal collections (explicit collection names, not a `web_*` wildcard), `physical_cards` |
| `find`, `insert`, `update`, `remove` | `web_community_groups` |
| `find`, `insert`, `update` | `web_school_tribe_memberships`, `community_suggestions` |
| `find`, `insert`, `remove`, and `createIndex` | `user_blocks` |
| `find`, `insert`, and `createIndex` | `peer_actions` |
| `find`, `update` | `notification_pauses` |
| `find`, `update` | `web_community_join_links` |
| `find`, `insert` | `web_community_join_link_jobs` |
| Read, insert, and `createIndex` | `admin_audit`, `community_drafts` |
| Read and update | `user`, `chat`, `auth_attempt`, `auth_qr`, `community_membership` |
| Read, insert, and remove | `community_attach` |
| Read and insert | `community_announcement`, `community_moderation`, `student_events` |
| Update and insert | `community_id_refresh` |
| Insert | `student_cancellations` |
| Read | `audit`, `auth_passkeys`, `community_membership_event`, `student_pending_migrations` |

`GLOBAL_ADMIN_IDS` lists the Mongo ObjectIds of portal operators. Community managers work only with their own groups.

## Commands

Run in the API container. `TAS` is `campus.short_name` and `24_03_TAS` is `wave_name`, as the bot stores them.

```sh
python -m web21.manage wave TAS TSH 24_03_TAS 3
python -m web21.manage tribe TAS Blue https://assets.example.org/blue.svg nickname
python -m web21.manage adm nickname
python -m web21.manage requests
python -m web21.manage approve REQUEST_UUID
python -m web21.manage reject REQUEST_UUID
python -m web21.manage security-review CLIENT_UUID passed   # or revoke
```

The first wave gives the campus a permanent number. Card numbers are described in [card workflows](card-workflows.md).

Before approving an app check who owns the domain, the callback and the scopes. Approval registers a public authorization-code client in Hydra; run it again if it was interrupted. To change an approved domain, submit a new request and retire the old client. The green badge is a separate decision made with `security-review` after reading the app's code; it shows on consent pages and QR codes opened after the change.

## Sign-in

- **Email.** A six-digit code goes only to the school mailbox of the nickname: five tries in five minutes, in the same browser. A new student waits until the bot worker has checked School 21.
- **Telegram** is optional. A one-use link of three minutes attaches an existing account through @id_21bot.
- **QR.** A student opens a code of the sign-in page with the scanner, from an image or by link. It lives 120 seconds and signs in only the device that shows it. The QR on a student card is a public profile link and cannot approve a sign-in.
- **Passkey on a phone.** The portal's own sign-in page shows a two-minute code for a phone that has a passkey. Both devices must use the same HTTPS address.
- **Face ID** is off by default. Its head movements are **not a validated protection against recordings or masks**. Read [camera sign-in](camera-sign-in.md) before turning it on.

Device sessions last 30 days. Adding a passkey, linking Telegram and other changes that could lock the owner out need a sign-in from the last five minutes. When an administrator relinks or invalidates an account, every connected app is disconnected as well. Adding an account needs a new proof through Telegram, school email or Face ID; the main account is chosen per device. Connected apps show where access was granted, not whether the app is online. Disconnecting an app cannot recall data it already has.

## Proof of a card

A card holder can show a code for 60 seconds. A scanner checks that the address is exactly `https://app.21id.uz/verify`, then sends the fragment as `token` in a JSON POST to `/api/verify`. The answer holds nickname, campus, student_id, name and surname; students can edit their names. A code works once, a newer code cancels it, and a used or expired one returns 410. It is not an OAuth token.

## Test apps

A new application gets a sandbox client at once; production needs review. The owner gets a one-hour token from `POST /api/apps/{id}/test-token`; a server sends it as a Bearer to `POST /api/test/userinfo` and receives made-up data. Only the owner and students who accept the bot's invitation within seven days can sign in to it.

## Public profiles

Students publish their page themselves; an unpublished page looks the same as an unknown student. The portal serves `/@nickname` and the older `/p/<card-id>`. 21id.uz redirects `21id.uz/<nickname>` there; [nginx.public-profiles.conf](../nginx.public-profiles.conf) does the same for another server.

## Checks

```sh
uv run ruff check web21 tests && uv run ruff format --check web21 tests
uv run ty check web21
uv run python -m scripts.export_openapi --check
uv run pytest
cd frontend && npm run lint && npm test && npm run build
```

With `TEST_MONGO_URI` of a disposable replica set the concurrency tests run too; they create and drop their own database. CI also builds both images and runs CodeQL.
