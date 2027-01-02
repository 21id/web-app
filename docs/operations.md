# Running the portal

React and TypeScript frontend, FastAPI backend, and the bot's MongoDB database. The proxy sends `/auth` and `/auth/*` of `app.21id.uz` to [auth-api](https://github.com/21id/auth-api), `/api/*` to this API and everything else to the frontend.

For a production release follow [ops/deploy](../ops/deploy/README.md).

## Set up

1. Install Python 3.14, uv and Node 24. Run `uv sync --locked`, then `cd frontend && npm ci`.
2. Copy `.env.example` to `.env`. Set Mongo, Hydra's **private** admin address and the private S3 bucket. The S3 key needs only GetObject, PutObject and DeleteObject under `profiles/`; turn public access to the bucket off.
3. On a trusted computer run `uv run python -m web21.keys` and enter the bot token. It writes `.telegram.env`; the API itself never needs the token. Run it again whenever the token changes: [key rotation](key-rotation.md).
4. Use the bot's database, as a replica set or sharded cluster (transactions). Apply the bot migrations first. Indexes are created at startup.
5. For local work run `uv run python -m scripts.run_local [--port 8000]` and `cd frontend && npm run dev`. Every address defaults to this machine, `.env` files are not read, and it does not start while a setting names another host; `--allow-host HOST` permits one on purpose. Plain `uvicorn web21.main:app --no-access-log` keeps the production defaults. Real Telegram sign-in needs HTTPS and a domain registered in BotFather.
6. In Docker, attach Hydra and auth-api (port 8000) to the external network `21id`, and run `docker network create 21id-internal` for the [mini-app host](mini-apps.md#runtime-api). Then `docker compose up -d --build`. End TLS in front of `127.0.0.1:8080`, keep the original path and limit requests by the real client address.

Redis, SMTP with STARTTLS and `OTP_KEY` (a separate secret of at least 32 characters, the same on every replica) are needed for email codes. Hydra needs PKCE enforcement and public and pairwise subjects: `docs/deployment.md` in the [auth-api repository](https://github.com/21id/auth-api).

## Mongo permissions

Give the portal rights on named collections, not on `web_*`. The bot and auth-api use their own users. [Issuance](issuance-and-apps.md#narrow-access-and-key-handling) and [community features](community-features.md#narrow-mongo-privileges) list theirs.

| Actions | Collections |
| --- | --- |
| Read, write, and `createIndex` | Existing portal collections (explicit collection names, not a `web_*` wildcard), `physical_cards` |
| Read, write, and `createIndex` | `web_widgets`, `web_widget_data` (expires after 24 hours), `web_dashboards`, `web_welcomes` |
| `find`, `insert`, `update`, `remove` | `web_community_groups` |
| Read, write, and `createIndex` | `app_message_stats` (daily message counts per app, expires after 180 days) |
| Read, write, and `createIndex` | `app_visit_days` (daily visit totals per app, kept 400 days), `app_visit_students` (a keyed hash and the last visit per app, 35 days). Visits of ordinary sign-ins are read from `audit` |
| Read, write, and `createIndex` | `ai_usage` (expires after 90 days), `ai_days`, `ai_totals` |
| Read, write, and `createIndex` | `app_mail_invites`, `app_mail_queue` (both expire 30 days after the event). Missing rights close app mail and the data export; an account or app deletion still ends, and its mail is erased every 30 s again until the rights are there |
| `find`, `insert`, `update` | `app_mail_blocks` |
| Read, write, and `createIndex` | `web_roster` (students listed by CSV, 180 days unless they join), `web_invites`, `web_roster_imports` (rows of an import, 30 days) |
| Read, write, and `createIndex` | `web_invite_batches` (30 days after the last mail) |
| `find`, `insert`, `update` | `ai_settings` |
| `find`, `insert`, `update` | `web_school_tribe_memberships`, `community_suggestions` |
| `find`, `insert`, `remove`, and `createIndex` | `user_blocks` |
| `find`, `insert`, and `createIndex` | `peer_actions` |
| `find`, `update` | `notification_pauses` |
| `find`, `update` | `web_community_join_links` |
| `find`, `insert` | `web_community_join_link_jobs` |
| Read, insert, and `createIndex` | `admin_audit`, `community_drafts` |
| Read, insert, update, and `createIndex` | `user` (inserts only create staff accounts, keep the School 21 record after a deletion and create the account of a person joining by a personal link) |
| Read and update | `chat`, `auth_attempt`, `auth_qr`, `community_membership` |
| Read, insert, and remove | `community_attach` |
| Read and insert | `community_announcement`, `community_moderation`, `student_events` |
| Update and insert | `community_id_refresh` |
| Insert | `student_cancellations` |
| Read | `audit`, `auth_passkeys`, `community_membership_event`, `student_pending_migrations` |

Before a release, `ops/deploy/check_release.sh web|bot NEW_IMAGE RUNNING_CONTAINER` compares the collection access in the new image with the privileges of its database user. It exits non-zero on a missing action or on access it cannot read from the code; do not release then. Grant the exact action on the exact collection, or declare the access in `ops/deploy/check_mongo_role.py`.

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

## Adding students by CSV and inviting them

Administrators open Students, Add from CSV. The people of a file are stored in `web_roster`, never in `user`: no service can sign them in, find or message them. The API asks School 21 about each of them in the background (needs `S21API_LOGIN` and `S21API_PASSWORD`): confirmed, not found, blocked or not active, campus differs, or waiting while School 21 does not answer. Only confirmed people can be invited. A person not joined after 180 days is deleted.

With "No email code needed" (a confirmation is asked) the invitation carries a one-time link of 14 days that proves the mailbox; School 21 is asked again at joining when the last answer is older than a day. Without it, and for anybody without the link, the emailed code is asked as usual.

Invitations need SMTP and `APP_MAIL_KEY`. `INVITE_MAIL_PER_MINUTE` (5), `INVITE_MAIL_PER_HOUR` (100) and `INVITE_MAIL_PER_DAY` (400) cap them; the hour and day counts include the invitation mails of apps, never sign-in codes. `INVITE_SMTP_HOST`, `_PORT`, `_LOGIN`, `_PASSWORD` and `_SENDER` set a separate mail account. A refusal that is not about one recipient stops the whole queue for a growing time, shown in administration. A mail whose answer was lost counts as probably sent and is not sent again. Without rights on the four collections the API starts and sign-in works; these pages fail.

## Sign-in addresses of apps

The portal registers every address an app signs in from in Hydra: the redirect URI and domain from the form and, for a hosted app with an approved mini-app, `https://<slug>.21app.uz/` and each verified custom domain. If Hydra does not answer, the change is saved and retried every minute.

Apps registered before this need one run. It prints the missing redirect URIs, CORS origins and scopes, only adds them, and writes nothing without `--apply`:

```sh
python -m web21.sync_clients [--app APP_ID]
python -m web21.sync_clients [--app APP_ID] --apply
```

Deploy web-app first, then run it, then redeploy hosted apps with the new SDK.

## AI for mini-apps

Set `ANTHROPIC_API_KEY` on web-api only; without it the AI API answers `503 ai_unavailable`. web-api needs HTTPS access to `api.anthropic.com`. Set a spending limit in the Claude Console too. nginx must pass `/api/v1/ai/` on without buffering and wait 130 seconds (`nginx.conf` does). Limits, models and prices: Administration, Settings, AI. [How it counts](mini-apps.md#ai-api).

## App directory

21app.uz is not live yet. Its setup is described under [widgets and the directory](mini-apps.md#widgets).

## Campus networks

Many students share one campus address. List those networks to widen the per-address limits; per-student limits do not change.

- web-api: `CAMPUS_NETWORKS=<CAMPUS_CIDR>,<CAMPUS_CIDR>` and `CAMPUS_IP_MULTIPLIER` (1–100, default 10).
- auth-api: the same two variables.
- UI image: mount your own file over `/etc/nginx/campus.conf`, one `<CAMPUS_CIDR> 1;` per line. Those addresses use a separate zone of 100 requests a second instead of 10.
- App host (`serverless/deploy/.env`): the same `CAMPUS_NETWORKS` and `CAMPUS_IP_MULTIPLIER`, for the per-address limits of hosted apps and of the deploy API.

## Community visibility and preferences

Two one-time migrations add new fields and keep the old ones. Both only report without `--apply`; a second run changes nothing. Run them with the new release's image, in this order:

1. Back up the database: `mongodump --uri='<MONGO_URI>' --db=<MONGO_DB> --gzip --archive=<BACKUP_FILE>`.
2. `python -m web21.migrate_communities` and read the report, above all `listed_but_private`: these show in the portal now and would become private. Also check `link_newly_visible` (title, ID, link type): these become public with a Telegram link the old portal did not list. `skipped` rows without a `community_id` need the bot migrations first; rows sharing one `chat_id` are never converted.
3. `python -m web21.migrate_communities --apply`. Keep the printed `run_id`; `changed_meanwhile` lists rows edited during the run, which were not written.
4. `python -m web21.migrate_preferences`, then `--apply`. An earlier "off" for app messages is kept. Students recognised at terminals get the choice `on`; enrolled students without it stay off and are only counted.
5. Deploy the bot and web-app together, soon after step 3. The previous bot does not know the card order messages and leaves them waiting.
6. Right after the deploy run `python -m web21.migrate_communities --later-changes`. It lists what owners changed in the old release between steps 3 and 5, and exits with 1 while something is left to apply: `still_public` was hidden by the owner but is public now. Then run it with `--apply`. Rows in `edited_in_new_portal` need a person.
7. Run `python -m web21.migrate_preferences --apply` once more, for messages turned off between steps 4 and 5.

A public community is one with `is_public: true`; all others become private. [Community features](community-features.md#visibility-links-and-logos) describes what that means.

To roll back, stop the new web-app and bot, so that nobody changes a choice. Then look first, and write:

```sh
python -m web21.migrate_communities --rollback <RUN_ID>
python -m web21.migrate_communities --rollback <RUN_ID> --apply
```

Rollback first hides, in the old fields, communities whose visibility was changed to private in the new release, and private ones whose choice cannot be traced to the migration (`kept_private`). A community private only because the migration made it so, for example after a new link or logo, keeps its old fields. It then removes the new fields from rows of that run which were not edited since (a new logo counts); `edited` rows keep them, and the old release does not read them. App messages need no step: turning them off writes both fields. Then start the previous release. It does not know the card photo review, so check orders with `photo_status` `pending` or `rejected` by hand before printing.

## Card orders

A student cancels an unpaid order with `POST /api/issuance/orders/{id}/cancel`; an operator uses `POST /api/admin/card-orders/{id}/cancel` with a `reason`. The payment provider is asked first. A paid order answers `409 order_already_paid`; if the payment cannot be checked, `503 payment_status_unknown` and nothing changes. An order whose payment was never confirmed as created can be cancelled only by an operator with `confirm_unknown: true`. A student can create 5 orders in 24 hours; more answer `429 order_limit` with `retry_after`.

With live payments on, an order with a payment that is still unpaid after 24 hours is cancelled the same way; on the first pass after the upgrade this includes older unpaid orders. A cancelled order is still checked for 7 days, because the old payment page may accept money: a late payment sets `needs_refund`, is shown to administrators and never revives the order. Refund it with the provider.

## Card numbers

Before a release, run `python -m web21.duplicate_documents` with the web-app's `MONGO_URI` and `MONGO_DB`. It only reads, lists legacy numbers carried by more than one physical card (`<number>: <card ids>`) and exits with 1 while there are any. Resolve them first: a payment for such a card cannot be settled. If one is met later, the order stays `reserved` with its payment (nothing prints or cancels it), `admin_audit` gets `issuance.document_conflict` with the order id, and the next payment check settles it once the number is free.

The first wave gives the campus a permanent number. Card numbers are described in [card workflows](card-workflows.md).

Before approving an app check who owns the domain, the callback and the scopes. Approval registers a public authorization-code client in Hydra; run it again if it was interrupted. To change an approved domain, submit a new request and retire the old client. The green badge is a separate decision made with `security-review` after reading the app's code; it shows on consent pages and QR codes opened after the change.

## Sign-in

- **Email.** A six-digit code goes only to the school mailbox of the nickname: five tries in five minutes, in the same browser. A wrong code answers `400 email_code_invalid` with `attempts_left` (0 means request a new one); a code with no tries or time left answers `410 email_code_expired`. A new student waits until the bot worker has checked School 21.
- **Telegram** is optional. A one-use link of three minutes attaches an existing account through @id_21bot.
- **Sign in with Telegram** uses a link to the bot (`BOT_USERNAME`), so the bot must be running and share the portal's database. The request lives five minutes until it is answered in the bot and ten more for the email code, in `web_telegram_signins` (TTL index; the portal role needs read and write, the bot role too). Pressing the matching number only hands over a nickname, linked or not: the school email code must prove it (the message names the device and time). Signing in connects nothing: the student is then offered "Connect Telegram?" for five minutes, which never replaces a link or takes it from another student. A second Telegram account opening the same link makes the request unusable. The holder of the connected Telegram has a separate budget of 10 codes a day, so strangers who spend the nickname's cannot lock the student out. The bot's "This was not me" queues `web_signin_revocations`. From the student's connected Telegram (decided at sign-in) it signs the account out everywhere, ends app and command-line access and takes back what was added since; from any other it ends only the session that request opened and what that session added. The portal retries until done (look for "A sign-in was not undone yet" in its log), and then the bot says so. The bot role needs write on `web_logins`, `web_devices`, `web_handoffs` and `web_signin_revocations`; the portal role needs read and write on the last. Limits: 10 requests per browser and 60 per address (more on campus) in ten minutes, and 10 opened per Telegram account. The Telegram widget, and so the BotFather domain, is still needed to confirm identity.
- **QR.** A student opens a code of the sign-in page with the scanner, from an image or by link. It lives 120 seconds and signs in only the device that shows it. The QR on a student card is a public profile link and cannot approve a sign-in.
- **Passkey on a phone.** The portal's own sign-in page shows a two-minute code for a phone that has a passkey. Both devices must use the same HTTPS address.
- **Face ID** is off by default. Its head movements are **not a validated protection against recordings or masks**. Read [camera sign-in](camera-sign-in.md) before turning it on.

Device sessions last 30 days. Adding a passkey, linking Telegram and other changes that could lock the owner out need a sign-in from the last five minutes. The student can confirm the active account again (`/api/me/reauth`) by school email, passkey or a new Telegram widget login, without switching accounts; proof of another account answers `403 reauth_wrong_account`. `POST /api/logout` and signing out the current device sign the browser out of every linked account. Ending all sessions (`POST /api/me/sessions/end`) ends the active account's sessions on all devices and signs this browser out completely; signing out another device removes only the active account there. When an administrator relinks or invalidates an account, every connected app is disconnected as well. Adding an account needs a new proof through Telegram, school email or Face ID; the main account is chosen per device. Connected apps show where access was granted, not whether the app is online. Disconnecting an app cannot recall data it already has.

## Proof of a card

A card holder can show a code for 60 seconds. A scanner checks that the address is exactly `https://app.21id.uz/verify`, then sends the fragment as `token` in a JSON POST to `/api/verify`. The answer holds nickname, campus, student_id, name and surname; students can edit their names. A code works once, a newer code cancels it, and a used or expired one returns 410. It is not an OAuth token.

## Test apps

A new application gets a sandbox client at once; production needs review. The owner gets a one-hour token from `POST /api/apps/{id}/test-token`; a server sends it as a Bearer to `POST /api/test/userinfo` and receives made-up data. Only the owner and students who accept the bot's invitation within seven days can sign in to it.

## Public profiles

Students publish their page themselves, under Profile → Public profile (`/profile/public`); an unpublished page looks the same as an unknown student. The portal serves `/@nickname` and the older `/p/<card-id>`. 21id.uz redirects `21id.uz/<nickname>` there; [nginx.public-profiles.conf](../nginx.public-profiles.conf) does the same for another server.

## Checks

```sh
uv run ruff check web21 tests && uv run ruff format --check web21 tests
uv run ty check web21
uv run python -m scripts.export_openapi --check
uv run pytest
cd frontend && npm run lint && npm test && npm run build
```

With `TEST_MONGO_URI` of a disposable replica set the concurrency tests run too; they create and drop their own database. CI also builds both images and runs CodeQL.

## Account deletion and backups

Deletion removes data from the live database, the bucket and Redis. Older backups still hold it until they expire: keep database and bucket backups for a fixed, short period, and turn on expiry for old object versions if the bucket is versioned.

A finished request keeps only its dates, its source and a hash of the old record id. After restoring a backup, repeat the deletions before the portal and the bot are opened to students:

```
python -m web21.account_deletion ledger > ledger.json   # before the restore, from the current database
python -m web21.account_deletion replay ledger.json     # after the restore
```

Keep a current copy of the ledger with the backups, in case the current database is lost. The running portal then erases the queued accounts. Requests that were still waiting at the time of the backup come back as they were; compare them with the current `account_deletions` collection and cancel those the students had cancelled.

The portal role needs delete rights on every collection listed in `INVENTORY` in `web21/account_deletion.py`, and the storage key needs delete rights on the bucket.

## Stuck deletions

A request must finish within a day of becoming due. The portal checks every 30 seconds: it logs an error, mails the global administrators once a day (needs SMTP) and marks the request `stuck` in administration. To check by hand (exit status 1 means something is stuck):

```
python -m web21.account_deletion stuck
```

`error_code` and `steps` show where it stopped. `deletion_blocked`: the student became an owner again during the wait. `bot` `waiting`: the bot is down or cannot reach Telegram. Otherwise fix the named service and retry the request.

## Data of removed hosted apps

Withdrawing a hosted app, or deleting its owner's account, asks the app host to erase it (`DELETE /internal/apps/{id}`) and repeats until the host confirms. The app stays in `retired_apps` until then, and the owner's deletion is not finished.

`python -m web21.account_deletion stuck` also lists apps not erased after a day. Usually the host is down or `MINI_HOST_URL` / `HOST_INTERNAL_TOKEN` are wrong. Host backups hold the data until they expire. Only a row with `manual: true` (an app id the host cannot accept) needs work by hand: remove the app's data on the host, then delete the row from `retired_apps`.

## Card photo leftovers and export files

Run once after the release, then whenever wanted. It touches only `profiles/print/`: print portraits older than 7 days that no record in the database names. It lists them; `--apply` deletes and prints each deleted key.

```
python -m web21.account_deletion orphan-photos
python -m web21.account_deletion orphan-photos --apply
```

`orphan-photos` reads every collection, so it needs a database user that can list and read them all; the portal's own user cannot.

If more than a fifth of the old portraits look unused, it stops and asks for `--apply --confirm <exact number>`. Check the list and that the command points at the right database first: against an empty or wrong database every portrait looks unused.

Export files are removed by the portal when their link expires. Also give the bucket a lifecycle rule that expires `exports/` after 1 day, for files a stopped process left behind.

## Pauses that follow a deleted account

An administrator's sending pause or a student's own pause follows a re-registration for at most about six months (180 days, to the start of the next month), also when it had no end. It is removed when it ends.

## Terminal room grants (smart-device)

The terminals keep room grants with the student's nickname and no end date, and the portal cannot see them. When a deletion is requested (administration shows the nickname until it completes), remove that nickname's grants in the smart-device administration. Also review its grants from time to time for students who no longer use 21ID.
