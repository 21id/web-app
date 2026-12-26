# 21ID student account

React + TypeScript on mobile and desktop, backed by FastAPI and the bot's MongoDB database. The bot opens https://app.21id.uz. An ingress sends /auth and /auth/* to the separate [OAuth service](https://github.com/21id/auth-api), /api/* to this API and browser routes to the SPA.

## Run

1. Install Python 3.14, uv and Node 24. Run `uv sync --locked`, then `cd frontend && npm ci`.
2. From the repository root, copy .env.example to .env and configure Mongo, Hydra's **private** admin address and the private Cloupard S3 bucket. Supply AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY in the process environment (Compose reads .env). Grant only GetObject, PutObject and DeleteObject under profiles/. Disable public bucket access.
3. On a trusted operator machine, run `uv run python -m web21.keys` and enter the bot token interactively. Deploy the resulting .telegram.env through the secret manager. The web API never needs permission to send Telegram messages. Rotate both keys whenever the bot token changes; see [docs/key-rotation.md](docs/key-rotation.md).
4. Use the same Mongo database as the bot and grant the portal the collection permissions below. Use a replica set or sharded cluster for transactions. Index initialization is idempotent at startup. Apply the bot migrations before starting the portal.
5. Run `uv run uvicorn web21.main:app --no-access-log` and `cd frontend && npm run dev`. Use HTTPS and a registered test domain for real Telegram sessions. Set the bot's login domain in BotFather, configure the Mini App and the bot menu for app.21id.uz.
6. For deployment attach hydra and auth-api (port 8000) to the external Docker network 21id. Create the second one with `docker network create 21id-internal`: `web-api` joins it for the mini-app host, which must not be on `21id` (see docs/mini-apps.md). Provide access to Mongo on that network. Run `docker compose up -d --build`. Terminate TLS on the host in front of 127.0.0.1:8080, forward the original path and rate-limit by actual client IP there. Never publish Hydra's admin port. Follow auth-api's issuer, PKCE and CORS instructions.

### Mongo permissions

Grant the portal collection-scoped privileges in the shared database. The bot and auth service use their own Mongo credentials.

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

Set `GLOBAL_ADMIN_IDS` to the comma-separated Mongo ObjectIds of the portal operators. Community managers can work within their assigned groups. Run the bot with migration 009 applied and grant it the corresponding Telegram group administrator permissions so it can attach groups, process moderation and announcements, and update student IDs posted in groups.

## Community features: Git-only release

Community grouping, the signed-in student directory, useful chats, owner-private join links
and automatic tribe membership are documented in
[docs/community-features.md](docs/community-features.md), including the API
contract, privacy rules and collection-scoped bot privileges. This feature release
is Git-only: review source changes without deployment, production data access,
live Telegram calls or live School 21 tests. The deployment instructions elsewhere
in this README are not authorization to execute them for this release.

## Operations

Run these in the API container or a trusted environment with the same configuration. The examples assume campus.short_name TAS and wave_name 24_03_TAS. Use actual bot values.

```sh
python -m web21.manage wave TAS TSH 24_03_TAS 3
python -m web21.manage tribe TAS Blue https://assets.example.org/blue.svg nickname
python -m web21.manage adm nickname
python -m web21.manage requests
python -m web21.manage approve REQUEST_UUID
python -m web21.manage reject REQUEST_UUID
```

The first wave creates an immutable campus number (01–99). Each campus has unique three-letter and wave codes. A transaction allocates the next wave serial (001–999) and digital document serial (000001–999999), and generates a random five-digit SPIC once. Digital numbers use D, the immutable three-letter campus code, a space and six digits (for example DTAS 000001). Legacy S and A numbers retain their campus and serial and are displayed in the digital format. Classic physical card applications receive a separate C-prefixed campus serial; replacements receive a new number. SPIC is not an authentication factor. ISIC and real names are student-provided. QR pages show only nickname and campus while verified.

Review requests for ownership of the exact HTTPS domain, a safe callback and minimal scopes. Approval registers a public authorization-code client in Hydra. Enable PKCE enforcement in Hydra. Re-run approval after an interrupted registration. Students can edit requests until review starts. To change an approved domain, submit a replacement request and retire the old client in Hydra. Hosting and subdomain preferences are requests for manual fulfillment. No DNS records or hosting resources are provisioned automatically.

Device sessions last 30 days. Adding an account requires independent verification through Telegram, school email or an enabled face provider. The selected main account is per device. Revoking a device removes that student's access only. Connected apps lists remembered and offline OAuth grants grouped by client, with recent browser and operating system labels from consent approvals. These labels describe where access was granted and cannot identify hardware or prove a client is online. Revoking consent does not erase data already held by a client.

## Checks

```sh
uv run ruff check web21 tests
uv run ruff format --check web21 tests
uv run ty check web21
uv run pytest
cd frontend && npm run lint && npm test && npm run build
```

Set TEST_MONGO_URI to a disposable replica set to run the concurrency test. It creates and drops a uniquely named test database. CI also builds both container images (card workflows: [docs/card-workflows.md](docs/card-workflows.md); key rotation is offline, see [docs/key-rotation.md](docs/key-rotation.md)) and analyzes Python and JavaScript/TypeScript with CodeQL.

## OAuth sign-in codes and application review

Give the portal read and update permission on auth_qr in the same database as auth-api. Use the mobile scanner to open a code issued by the hosted sign-in page. The scanner accepts a camera frame, uploaded QR image or the complete sign-in link. A 120-second code authorizes login on the originating device only. Review requested permissions there. The QR on a student card is a public verification link and cannot approve login.

Portal sign-in also offers **Use a passkey on your phone**. Scan the two-minute code with a phone signed into the portal, review the request, and approve with a passkey registered on that phone. The originating browser alone can complete the request. Both devices must reach the same HTTPS portal origin; `localhost` on a phone refers to the phone itself. Native browser passkey sign-in may also offer cross-device authentication when the browser and platform support it.

App registration and security review are separate operator decisions. After reviewing the application code, use the management command with the Hydra client UUID. The green badge requires the boolean metadata.security_reviewed value true. Removing it takes effect on newly loaded consent pages and newly issued QR codes.

```sh
python -m web21.manage security-review CLIENT_UUID passed
python -m web21.manage security-review CLIENT_UUID revoke
```

The card uses the original bilingual SVG artwork with live profile fields. Unknown dates appear as dashes. Older cards without issued_at keep their identifiers and have no inferred issue date.

## Student access and deployment order

1. Apply the bot migrations before taking sign-ins. The bot worker reads web_onboarding, checks the School 21 platform and resolves the verified Mongo user. Telegram remains optional. Email and face sessions bind to the Mongo identity. Telegram sessions also require a matching live Telegram link.
2. Connect Redis, Mongo, STARTTLS SMTP and private S3 on the identity network. Set OTP_KEY to a separate high-entropy secret of at least 32 characters. Use the same key on every portal replica. Trust forwarded IPs only from the controlled proxy. Enforce request limits at the public ingress.
3. Configure Hydra with PKCE and both public and pairwise subjects, including a stable, private pairwise salt. Deploy auth-api with access to the shared portal collections for handoffs, profile photo tickets, sandbox authorization and consent. Point AUTH_INTERNAL to its private base URL. The portal validates requested permissions against GET /auth/scopes.
4. Deploy the portal API, then its static frontend. The profile page contains the photo editor, identity settings and optional Telegram linking. The card page keeps public profile links and one-use verification separate. More groups devices, accounts, connected apps and developer tools.

### Email and Telegram

The portal sends a six-digit code only to the nickname's school mailbox. Redis limits delivery, and the challenge permits five attempts over five minutes in its original browser. A first-time student waits for the bot worker before receiving access. A single-use three-minute link can attach an existing Telegram identity via @id_21bot. It does not create a Telegram account. Students can skip linking and continue to the requesting app using a browser-bound 45-second handoff.

### Local Face ID experiment

21ID Face ID is disabled by default. It can be enabled only after an operator provisions the OpenCV YuNet face detector and SFace recognizer ONNX models locally. Set `FACE_ENABLED=true`, `FACE_DETECTOR` and `FACE_RECOGNIZER` to their read-only paths, and `FACE_DETECTOR_SHA256` and `FACE_RECOGNIZER_SHA256` to the independently verified SHA-256 hashes of those exact files. Obtain models from the [OpenCV Zoo](https://github.com/opencv/opencv_zoo); verify model origins and licenses. Generate a Fernet key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`, store it as `FACE_ENCRYPTION_KEY` in a secret manager, and set a `FACE_THRESHOLD` calibrated on representative consenting users. Loss or rotation of the key requires reenrollment. Limit access to the key and database backups. Captures are processed locally in a temporary file; deploy with an encrypted, access-controlled temporary filesystem and appropriate retention policies.

Enrollment and replacement require a fresh school email or Telegram sign-in. The randomized head movements are a basic motion challenge, **not a validated presentation-attack detector**; recordings, masks, or other sophisticated attacks may defeat it. Model accuracy, thresholds, motion directions, accessibility, bias, and deployment security require independent validation before use. The service fails closed if the models, checksums, key or dependencies are missing. Email and Telegram remain available.

Captures are processed locally and discarded. To reject identical uploads across challenges, the portal retains a keyed digest of each capture indefinitely; rotating the face encryption key also resets this replay protection. Re-encoded or newly recorded video can bypass this check. The portal stores an encrypted reference embedding with the enrollment consent time. Revocation removes the reference, face-authenticated device memberships, and pending face handoffs. Disable request body logging across the deployment.

### Verification and development

A card holder can activate a 60-second proof. A scanner should validate the exact https://app.21id.uz/verify origin and path, then send the fragment as the token field in a JSON POST to /api/verify. Redemption is atomic. A newer code invalidates the previous one. Success returns nickname, campus, student_id, name and surname. Names are editable. An expired or consumed proof returns 410. Never use this proof as an OAuth token.

New student applications receive a separate sandbox client immediately. Production still requires review. Use POST /api/apps/{id}/test-token as the owner to mint or replace a one-hour token. A server can send it as a Bearer credential to POST /api/test/userinfo to receive scoped synthetic data. Real sandbox sign-ins are limited to the owner and students who accept a bot invitation within seven days. App icons are re-encoded and publicly readable. The secure badge requires independent operator review.

Signed-in history comes from consent grants in audit. Disconnect revokes the Hydra consent and records a timestamp so historical approvals disappear from the list. A later sign-in appears again. Previously shared information cannot be recalled.

### Public student profiles

Students manage their page from Public profile. Pages are unpublished by default and then look the same as unknown students. Students can publish their name, photo, and ordered profile modules. The portal serves `/@nickname` and keeps older `/p/<card-id>` links working. Both use the same publication settings.

Include [nginx.public-profiles.conf](nginx.public-profiles.conf) in the existing HTTPS server block for `21id.uz`. Use `@student_profile` as the fallback after existing site routes and static files, for example `try_files $uri $uri/ @student_profile;` on a static site. The fallback forwards short links such as `https://21id.uz/alex` to their public page on the portal.
