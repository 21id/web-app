# Deploying the 21ID upgrade (Docker + Dokploy)

## Server facts

Not verified yet: the server could not be reached. Fill these in before the first deploy; do not
assume them.

| Fact | Value |
| --- | --- |
| OS, CPU architecture, free disk, memory | unknown |
| Dokploy version, project and application names | unknown |
| Traefik network, entrypoint and certificate resolver names | unknown |
| How `app.` and `auth.21id.uz` reach the containers today | unknown |
| Where Mongo, Redis and Hydra/Postgres run, and their backup tooling | unknown |
| Docker subnet of the reverse proxy (for trusted proxies) | unknown |
| Currently deployed image tags of each service | unknown |

Note for the server check: the web `compose.yaml` publishes the UI on `127.0.0.1:8080` only, so
the TLS proxy must either run on the host or be attached to the UI through a Dokploy domain.

## Before

1. Record the running image or commit of every service (needed for rollback).
2. Run the end-to-end stack on the commit you deploy:
   `docker compose -f ops/e2e/compose.yaml up --build --abort-on-container-exit --exit-code-from e2e`
3. Run the read-only preflight on the server:
   `./ops/deploy/preflight.sh --env auth-api=<file> --env web-app=<file> --env web-app=<telegram file> --env bot=<file>`
4. Put new values into Dokploy's environment settings, never into git.
5. With each new web-api or bot image built, run the database rights check and stop if it fails:
   `./ops/deploy/check_release.sh web <new web image> <running web-api container>` (or `bot ...`).

## Operator steps in BotFather

Configure the bot's **Main Mini App** (BotFather -> the bot -> Bot Settings -> Configure Mini App)
with the portal URL `https://app.21id.uz`. Without it, the `t.me/<bot>?startapp=student_<nickname>`
profile links sent in groups do not open. Do this once web-app is healthy, then open such a link
to check it.

## Order

The bot goes before auth-api: the new auth-api sends version 2 sign-in requests that the old bot
drops. The new bot also accepts version 1, so it is safe next to the old auth-api.

Deploy bot, auth-api and web-app (steps 3-5) back to back. Until web-app is up, the new bot's
"Open student profile" and onboarding buttons lead to missing pages.

| Step | Do | Check |
| --- | --- | --- |
| 1. Backup | `mongodump` of the 21ID database, `pg_dump` of Hydra, a copy of every env file and of `FACE_ENCRYPTION_KEY`. Keep them off this server. | Restore the Mongo dump into a scratch instance. |
| 2. Migrations | Run the bot's ordered migrations from the new bot image (below). Hydra stays on the same version; if it changes, run `hydra migrate sql up` first. | Command exits 0; `migrations` lists the new entry. |
| 3. bot | Deploy the new image. | `GET /healthz` is 200; `getWebhookInfo` shows no error. |
| 4. auth-api | Deploy. | `GET /health/ready` is 200; sign in with a test account and approve in Telegram. |
| 5. web-app | Deploy `web-api` and `web-ui`, then register the docs client (below). | `GET /api/config` is 200; open the portal and the directory. |
| 6. docs | `docker compose up -d --build` in the docs repository. | The docs page loads; its test sign-in works. |
| 7. status | See [../status/README.md](../status/README.md). | All monitors are up. |

Migrations only add fields and indexes, so the old services keep working against them. The bot
also applies them at start; running them first makes a failure visible before anything restarts:

```sh
docker run --rm --network <data network> --env-file <bot env file> <new bot image> python3 -c \
  "import asyncio,os; from motor.motor_asyncio import AsyncIOMotorClient as C; from app.infrastructure.mongodb import migrations as m; asyncio.run(m.run(C(os.environ['MONGO_URI'])[os.environ['MONGO_DB_NAME']]))"
```

Docs client, once, inside the `web-api` container:

```sh
.venv/bin/python -m web21.platform_api register-docs-client https://docs.21id.uz/callback.html
```

The database user of web-api needs the new collection rights listed in
[docs/operations.md](../../docs/operations.md#mongo-permissions).

## New environment names

Omit optional settings to use their defaults. An empty value is not the same as omitting a
boolean or number. Secrets are set in Dokploy only.

| Service | Name | Note |
| --- | --- | --- |
| auth-api | `TRUSTED_PROXIES` | Proxy CIDRs, see below. Required: auth-api does not start in staging or production without it. |
| Hydra | `SERVE_PUBLIC_CORS_ALLOWED_ORIGINS` | `https://docs.21id.uz` (replaces the old list). Keep the other `SERVE_PUBLIC_CORS_*` values from auth-api's `docs/deployment.md`. |
| web-app | `TELEGRAM_BOT_ID` | The bot's public number (the part of the token before the colon), for the Telegram sign-in button. Not a secret. |
| auth-api, web-app | `GEOIP_DATABASE_PATH` | Optional `.mmdb` city database, the same file for both, mounted read-only. See [GeoIP database](#geoip-database). |
| auth-api | `FACE_SIGNIN_ENABLED` | `false`; must match web `FACE_ENABLED`. |
| auth-api | `DOCS_CLIENT_ID` | `21id-docs`; same value as web-app. |
| auth-api | `LIMIT_TARGET_STARTS`, `KNOWN_SOURCE_SECONDS` | Sign-in limits; defaults `10`, `2592000`. |
| web-app | `TRUSTED_PROXIES` | Default: loopback and private networks. Narrow it. |
| web-app | `DOCS_ORIGIN`, `DOCS_CLIENT_ID` | `https://docs.21id.uz`, `21id-docs`. Match `docsUrl` and `clientId` in the docs repository's `public/config.json` when changing the docs origin or client. |
| web-app | `GLOBAL_ADMIN_IDS` | Comma-separated Mongo ObjectIds of portal operators. Set this for operators who review apps, actions, message templates and reports. |
| web-app | `MODERATION_ADMIN_ID` | The bot's moderator, same value. Without it apps cannot send a card to everyone. |
| web-app | `APP_MAIL_KEY` | Random, 32+ characters, never changed. Without it apps cannot send invitations by mail. Optional: `APP_MAIL_STUDENT_DAILY`, `APP_MAIL_ADDRESS_DAILY`, `APP_MAIL_APP_DAILY` (20, 5, 500). Also needed for invitations to 21ID (`INVITE_MAIL_PER_MINUTE` 5, `_PER_HOUR` 100, `_PER_DAY` 400; optional `INVITE_SMTP_*`; `S21API_LOGIN` and `S21API_PASSWORD`). |
| web-app | `FACE_EMAIL_CODE` | `false`; `true` needs SMTP. |
| web-app | `FACE_MODELS_DIR` | Host directory mounted at `/models`; default `./models`. |
| bot | `WEBHOOK_BASE_URL`, `WEBHOOK_SECRET_TOKEN`, `WEBHOOK_SECRET_TOKEN_PREVIOUS`, `WEBHOOK_LISTEN_HOST`, `WEBHOOK_LISTEN_PORT` | Already read by the bot; now passed by its production compose file. |
| docs | `DOCS_HOST`, `TRAEFIK_NETWORK`, `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERT_RESOLVER` | Use the server's real Traefik names. |
| status | `STATUS_HOST`, `STATUS_CPUS`, `STATUS_MEMORY`, `TRAEFIK_NETWORK`, `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERT_RESOLVER` | See the status README. |

## Trusted proxy CIDR

Both APIs believe `X-Forwarded-For` only from trusted addresses; rate limits and the audit log
use the result. Find the subnet on the server (`docker network inspect <network>`) and list only
the networks the proxies connect from. Never `0.0.0.0/0`. auth-api sits behind `web-ui`, so it
must trust that network; with it empty, every visitor shares one address and one limit.

Check: sign in from a phone on mobile data; the Telegram request must show that phone's IP, not
a `10.`, `172.` or `192.168.` address.

## GeoIP database

Sign-in messages say approximately where a request comes from. The database is not in the
repositories or the images: the operator downloads a MaxMind-format city database (for example
MaxMind GeoLite2 City or DB-IP City Lite) under its own licence, which may require attribution,
keeps it on the server and mounts it read-only into auth-api and web-api. Lookups are local; no
address is sent anywhere. To update it, replace the file (monthly is enough) and restart both
services. A missing or broken file only removes the place from the messages.

## Public bridge routes

The UI proxy answers 404 for `/auth/hardware/*` except `/auth/hardware/reader/*`, and for
`/auth/issuance-keys`. A smart-device backend also calls `/auth/hardware/card/*` and
`/auth/hardware/proof/consume`: its `ID_AUTH_API` must reach auth-api directly (the example
uses `https://auth.21id.uz/auth`), not `app.21id.uz`.

`/api/room-identity/*` stays public, protected only by its bearer tokens, because the address
the smart-device calls from is not known. Restrict it to that address once it is.

## Face models

Face ID stays off unless you decide to turn it on. To enable it, follow
`docs/camera-sign-in.md`: provision the OpenCV YuNet and SFace ONNX files
in `FACE_MODELS_DIR` (nothing is downloaded automatically), verify their origin and license, set
`FACE_DETECTOR`, `FACE_RECOGNIZER`, `FACE_DETECTOR_SHA256`, `FACE_RECOGNIZER_SHA256`,
`FACE_ENCRYPTION_KEY` and a
calibrated `FACE_THRESHOLD`, then set `FACE_ENABLED=true` and `FACE_SIGNIN_ENABLED=true`.
The `web-api` user (65532) must be able to read the files.

## Health checks

| What | Request | Good |
| --- | --- | --- |
| web | `https://app.21id.uz/` and `/api/config` | 200 |
| auth-api | `http://auth-api:8000/health/ready` (inside the network) | 200 |
| Hydra | `https://auth.21id.uz/.well-known/openid-configuration` | 200 |
| bot | `/healthz` on port 8080 | 200 `ok` |
| docs | the docs host `/` | 200 |

A step is done only when its check passes and `docker compose ps` shows no restarting container.

## Rollback

Roll back in reverse order: docs, web-app, **auth-api before bot**, bot. Redeploy the recorded
image or commit and its previous env file.

- The new database fields and collections can stay; old code ignores them. Do not restore the
  Mongo dump for a code rollback: it would lose sign-ups made since the backup. Restore only if
  data was damaged.
- Face ID trouble alone: set `FACE_ENABLED=false` and `FACE_SIGNIN_ENABLED=false` and restart;
  face sessions end, other sign-in methods keep working.
- Status page: stop its compose application; the volume keeps its settings.
