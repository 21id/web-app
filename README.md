# 21ID student account

React + TypeScript on mobile and desktop, backed by FastAPI and the bot's MongoDB database. The bot opens https://app.21id.uz. An ingress sends /auth and /auth/* to the separate [OAuth service](https://github.com/21id/auth-api), /api/* to this API and browser routes to the SPA.

## Run

1. Install Python 3.14, uv and Node 24. Run `uv sync --locked`, then `cd frontend && npm ci`.
2. From the repository root, copy .env.example to .env and configure Mongo, Hydra's **private** admin address and the private Cloupard S3 bucket. Supply AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY in the process environment (Compose reads .env). Grant only GetObject, PutObject and DeleteObject under profiles/. Disable public bucket access.
3. On a trusted operator machine, run `uv run python -m web21.keys` and enter the bot token interactively. Deploy the resulting .telegram.env through the secret manager. The web API never needs permission to send Telegram messages. Rotate both keys whenever the bot token changes.
4. Use the same Mongo database as the bot. Grant read access to user, chat and auth-api's audit, read/write and createIndex only to web_* collections. Use a replica set or sharded cluster for transactions. Index initialization is idempotent at startup. The bot owns user and chat migrations.
5. Run `uv run uvicorn web21.main:app --no-access-log` and `cd frontend && npm run dev`. Use HTTPS and a registered test domain for real Telegram sessions. Set the bot's login domain in BotFather, configure the Mini App and the bot menu for app.21id.uz.
6. For deployment attach hydra and auth-api (port 8000) to the external Docker network 21id. Provide access to Mongo on that network. Run `docker compose up -d --build`. Terminate TLS on the host in front of 127.0.0.1:8080, forward the original path and rate-limit by actual client IP there. Never publish Hydra's admin port. Follow auth-api's issuer, PKCE and CORS instructions.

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

The first wave creates an immutable campus number (01–99). Each campus has unique three-letter and wave codes. Use adm before issuance for administrative staff. A transaction allocates the next wave serial (001–999) and campus document serial (000001–999999), and generates a random five-digit SPIC once. An existing card is returned unchanged. SPIC is not an authentication factor. ISIC and real names are student-provided. QR pages show only nickname and campus while verified.

Review requests for ownership of the exact HTTPS domain, a safe callback and minimal scopes. Approval registers a public authorization-code client in Hydra. Enable PKCE enforcement in Hydra. Re-run approval after an interrupted registration. Students can edit requests until review starts. To change an approved domain, submit a replacement request and retire the old client in Hydra. Hosting and subdomain preferences are requests for manual fulfillment. No DNS records or hosting resources are provisioned automatically.

Device sessions last 30 days. Adding an account requires separate Telegram proof. The selected main account is per device. Revoking a device removes that student's access only. Connected apps lists remembered and offline OAuth grants grouped by client, with recent browser and operating system labels from consent approvals. These labels describe where access was granted and cannot identify hardware or prove a client is online. Revoking consent does not erase data already held by a client.

## Checks

```sh
uv run ruff check web21 tests
uv run ruff format --check web21 tests
uv run ty check web21
uv run pytest
cd frontend && npm run lint && npm test && npm run build
```

Set TEST_MONGO_URI to a disposable replica set to run the concurrency test. It creates and drops a uniquely named test database. CI also analyzes Python and JavaScript/TypeScript with CodeQL.

## OAuth sign-in codes and application review

Give the portal read and update permission on auth_qr in the same database as auth-api. Use the scanner in the top bar or Devices to open a code issued by the hosted sign-in page. The scanner accepts a camera frame, uploaded QR image or the complete sign-in link. A 120-second code authorizes login on the originating device only. Review requested permissions there. The QR on a student card is a public verification link and cannot approve login.

App registration and security review are separate operator decisions. After reviewing the application code, use the management command with the Hydra client UUID. The green badge requires the boolean metadata.security_reviewed value true. Removing it takes effect on newly loaded consent pages and newly issued QR codes.

```sh
python -m web21.manage security-review CLIENT_UUID passed
python -m web21.manage security-review CLIENT_UUID revoke
```

The card uses the original bilingual SVG artwork with live profile fields. Unknown dates appear as dashes. Older cards without issued_at keep their identifiers and have no inferred issue date.
