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

A hosted app signs direct visitors in from `https://<slug>.21app.uz/` and its verified
custom domains; these are registered in Hydra
[automatically](operations.md#sign-in-addresses-of-apps). Approval of the mini-app also
adds its ordinary scopes to the app's OAuth client.

`messages.send` in the runtime API can answer `409 recipient_refused` (the student
turned app messages off) or `429 rate_limited`; see
[app messages](issuance-and-apps.md#applications-templates-and-identifiers).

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

## Widgets

An app can add up to six widgets to the student's main screen. They are listed under `widgets` in
`21id.json`; `serverless/examples/widget` is a working example, and `21id dev` shows them at `/widgets`.

- Each new or changed widget needs a review. Students keep the last approved version meanwhile.
  A deploy that does not touch a widget needs no new review for it.
- A widget runs in a closed frame: no storage, cookies or access to the portal, and requests to other
  servers are refused. It gets its data as messages through `@21id/app/widget`.
- A widget folder may hold pages, `.js`, `.mjs`, `.css`, `.json`, `.map`, `.txt`, images and fonts. A page
  may not have frames, links other than stylesheets, or `<meta http-equiv>`. `21id deploy` refuses the rest
  and names the file.
- `innerHTML` works; `outerHTML`, `insertAdjacentHTML`, `document.write`, frames and customized built-in
  elements do not. In Safari, a link to `#part` of the page closes the widget: use a button.

How strong the isolation is: the browser enforces the policy headers, and a script of ours adds
further limits where a browser has none. It is not a guarantee, so a reviewer still reads the code of
every widget. After a change to the frame, run `bun run test:browser` in the serverless repository.

- A widget without its own colours follows the student's theme. In Safari this needs
  `connectWidget` from the SDK. Your own CSS or `color-scheme` meta wins. If you set a text colour,
  set a background too.
- 21ID asks the app's server for the data, with a one-minute session limited to the widget's scopes. The
  answer is JSON up to 64 KB within 5 seconds, and is kept for `refresh_seconds` (60 at least).
- An app on its own server deploys only the widget files. Its address must answer over HTTPS on port 443
  without redirects.
- The marketplace shows `demo` from the manifest and never calls the app.
- Suspending or hiding the app hides its widgets at once.

Deploy web-app before the apps host: the host reports widgets to `/api/internal/mini/widgets`.

`21app.uz` shows our own directory app. Run `python -m web21.manage directory <APP_ID>`, then set
`DIRECTORY_SLUG=directory` for both web-app and the host.

## Custom domains

The developer adds `TXT _21id.<domain> = 21id-verify=<token>` and points the domain to
`<slug>.21app.uz`. Several apps may claim a name; only the one DNS proves holds it, and a
new proof replaces a holder whose token is gone. 21ID re-checks daily, and a failing domain every
hour. After 24 hours of confirmed missing TXT proof the domain is no longer a sign-in address; DNS
that does not answer does not count. A domain that fails for 7 days is removed. `21id.uz`, `21app.uz`, `21-school.*` and country public suffixes are
refused.

## Short names and the CLI

A short name belongs to the first app that used it and is never released; one app may
hold five. CLI deploys, rollbacks and secret writes need a sign-in younger than 30
minutes. "End all sessions", account recovery and relinking revoke the CLI's consent.

## Real MongoDB checks

```sh
TEST_MONGO_URI='mongodb://<HOST>/?directConnection=true' uv run pytest tests/test_mini_apps.py
```
