# Mini-apps

A registered app may have one mini-app, either at its own HTTPS address or hosted at
`<slug>.21app.uz`. Settings and listing are separate from the OAuth client review:
an app is listed only when the app and the mini-app are approved and it is not hidden.
Until then only its owner, managers and accepted testers can open it (`sandbox: true`).
For a hosted app that launch URL carries a one-hour `21id_preview` token (HMAC with
`MINI_RUNTIME_TOKEN`); the host serves an unlisted app to nobody without it.
Editing an approved mini-app does not take it offline: the edit waits as a pending
change with its own revision. Approval swaps it in, rejection drops it. A special grant
is removed only when an approved change alters the source or address.

The docs console and the `21id` CLI (`CLI_CLIENT_ID`) manage apps with `apps:manage`
under `/api/v1/apps`, including `/{id}/mini` (read) and `/{id}/domains`.

## Opening and access

`POST /api/mini-apps/{id}/launch` returns a 5-minute Ed25519 JWS. Every launch carries
`sub`, `nickname`, `campus` and `wave`; anything beyond `openid` and `s21:campus`
needs consent first (`409 consent_required`). Public keys:
`/.well-known/21id-launch-keys.json`. A launch is exchanged once for a 12-hour session,
which ends on consent revocation, app rejection or suspension, account recovery or
relinking, and "end all sessions".

Rotate the signing key by putting the old public key (`x` in the JWKS) into
`MINI_LAUNCH_PREVIOUS_PUBLIC_KEYS`, setting a new `MINI_LAUNCH_PRIVATE_KEY`, and
removing the old one after 5 minutes.

## Runtime API

Before `docker compose up`, run `docker network create 21id-internal`. `web-api` and the
app host share it (`MINI_HOST_URL=http://21id-host:8080`, `WEB_APP_URL=http://web-api:8000`);
the host stays off the `21id` network, away from Mongo, Redis and Hydra.

`/session` and `/call` are limited per app (300 and 600 a minute, 6 at once, 16 for all
apps), and at most 120 calls a minute per app are logged.

`/api/internal/mini/*` is for the app host only: `Authorization: Bearer
MINI_RUNTIME_TOKEN`, reachable on the private network, answered with 404 by nginx.
Calls are logged for 30 days without parameters or results.

School 21 reads are limited to 1 per second per app, 3 per second for all apps, and
5000 per app per day (50000 with `school:students:read`).
Apps that are not listed share 1 per second and get 200 per app per day. At most six
gateway reads wait on School 21 at once. Only an administrator can
grant that scope, after a recent sign-in, and it works only while the app is listed.

## Hosting in the portal

Owners, managers and administrators read deployments, runtime logs and usage of a hosted
app under `/api/apps/{id}/mini/`, and can roll back after a recent sign-in. web-app checks
access and then calls the host (`MINI_HOST_URL`, `HOST_INTERNAL_TOKEN`); if the host does
not answer the route returns `503 hosting_unavailable`.

## Custom domains

The developer adds `TXT _21id.<domain> = 21id-verify=<token>` and points the domain to
`<slug>.21app.uz`. Several apps may claim a name; only the one DNS proves holds it, and a
new proof replaces a holder whose token is gone. 21ID re-checks daily and removes a domain
that fails for 7 days. `21id.uz`, `21app.uz`, `21-school.*` and country public suffixes are
refused.

## Short names and the CLI

A short name belongs to the first app that used it and is never released; one app may
hold five. CLI deploys, rollbacks and secret writes need a sign-in younger than 30
minutes. "End all sessions", account recovery and relinking revoke the CLI's consent.

## Real MongoDB checks

```sh
TEST_MONGO_URI='mongodb://<HOST>/?directConnection=true' uv run pytest tests/test_mini_apps.py
```
