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

### Opening without sign-in

An app whose live release has the change `optional_sign_in` (see
[compatibility dates](#compatibility-dates)) opens at once. The launch answers
`{url, protocol: 2, consent, scopes}` and no launch data, and the portal never tells the app
whether somebody is signed in to 21ID. The same app opens at `/mini/<slug>` for a visitor who is
not signed in: `GET /api/public/mini-apps/{slug}` names only listed apps of this kind.

- The app asks with `21id:sign-in` `{id, resume, reason?}`. The portal shows the consent sheet over
  the running app and answers `21id:signed-in` `{id, data}` or `21id:sign-in-declined` `{id, code}`.
- `resume: true` shows nothing. Without an earlier answer it gets `consent_needed` at once, without a
  request, so the time it takes says nothing either.
- Launch data comes from `POST /api/mini-apps/{id}/launch` with `sign_in: true`, which answers
  `409 consent_required` until the student has agreed. Such an app needs an answer also when it
  declares no permission.
- After a decline the app may prompt once more a minute, unless the student presses something in the
  app. Browsers without `navigator.userActivation` get the one prompt a minute only.
- Runtime calls without a session answer `401 unauthenticated`; with an ended one `401 invalid_session`.

## Compatibility dates

`21id.json` may hold `compatibility_date` and `compatibility_flags`. The host stores them with each
release, and reports the live one to `/api/internal/mini/release` after a deploy or a rollback; every
refresh of the app list repeats it until both sides agree. An app without a date has `2026-12-31` and keeps
today's behaviour for ever.

Each change is one entry in `web21/compatibility.py` and in `packages/host/src/compatibility.ts` of the
serverless repository: change both together. Code asks `compatibility.has(app, "<flag>")` and nothing else.

| On | Off | Since | What changes |
| --- | --- | --- | --- |
| `optional_sign_in` | `sign_in_on_open` | 2027-01-01 | The app opens without sign-in |
| `streaming_answers` | `buffered_answers` | 2027-01-01 | The app host passes `text/event-stream` on as it is written, up to 120 seconds |

Requests to `/api/v1` may name a date with `21ID-Version: YYYY-MM-DD`; an unknown one answers
`400 invalid_version`. Deploy web-app before the app host, or the host's reports are refused and repeated.

## AI API

`POST /api/v1/ai/chat/completions` and `GET /api/v1/ai/models` speak the OpenAI format and need
`Authorization: Bearer <app session>` of a student who allowed `ai:use`, plus proof that the app's
server is asking, because the browser holds the session too. An app hosted elsewhere sends its live
server API key in `X-21ID-App-Key`; a hosted app is refused there (`403 server_only`). Hosted apps go
through their host (`TWENTYONE_AI_URL`), which calls `/api/internal/mini/ai/` with the runtime token,
the app id of the container and the session. Staff accounts are refused (`403 not_a_student`).
web-app calls the
Anthropic Messages API (version 2026-10-21).

- Supported: `messages`, `stream`, `max_tokens` (up to 4096), `stop`, `tools`, `tool_choice`,
  `response_format`, images as `data:` URLs (4, together 5 MB). `temperature` must be 1 or absent and
  forced tools work only on `21id-fast`, as long as the models in Settings are set so. Everything else
  answers `400 unsupported_parameter` with its name.
- `json_schema` is enforced by the provider. `json_object` is an instruction to the model only.
- A request holds its highest possible price first and pays the real one after. When the app leaves, the
  answer is read to its end to learn the real use. A request that breaks counts its real input and all the
  output it could have had. What a stopped process leaves open counts in full after 5 minutes.
- A day and a month are counted in UTC. Requests that cost nothing do not count for the student.
- At once: 8 requests per app, 2 per student, 24 per process; 10 a minute per student and app, counted before the 120 a minute per app (`429 rate_limited`).
- Stored: `ai_usage` (app, student, model, tokens, cost, status; 90 days), `ai_days` (counts of a day)
  and `ai_totals` (per app and for all, per month). Never a prompt, an answer, a tool argument or an image.

Administrators change models, prices and limits in Settings, AI, and per app on its AI tab. The first
values are in `DEFAULTS` of `web21/ai_meter.py`. Before changing a model read its page:
[models](https://platform.claude.com/docs/en/models/overview),
[prices](https://platform.claude.com/docs/en/about-claude/pricing),
[forced tools](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools#forcing-tool-use),
[temperature](https://platform.claude.com/docs/en/api/migration-2026-10-21#sampling-parameters),
[reasoning](https://platform.claude.com/docs/en/build-with-claude/thinking/turn-off).

## Mail

`mail.invite` of a hosted app files an invitation, change, cancellation or reminder; 21ID writes and sends
it. An administrator allows it per app (app page, Hosting; recorded in the history) and the app must be
listed. `APP_MAIL_KEY` and the SMTP settings are needed, otherwise it answers `503 mail_unavailable`.

- Limits a day, all in settings: `APP_MAIL_STUDENT_DAILY` (20 new addresses of one student),
  `APP_MAIL_ADDRESS_DAILY` (5 mails to one mailbox), `APP_MAIL_APP_DAILY` (500 of one app).
- Stored: `app_mail_invites` (one per app, event and person; an outside address until 30 days after the
  event), `app_mail_queue` (words and link only until the mail is sent) and `app_mail_blocks` (keyed hashes of
  addresses that stopped these mails). Addresses are never logged.
- A permanent refusal (5xx) is final. A temporary one is tried for 3 days, up to half an hour apart. When the
  mail server is away or refuses the login, no mail is tried for 5 minutes, growing to an hour, so that the
  account that also sends sign-in codes is not locked. Each mail has one `Message-ID`, so a mail
  that was accepted just before the process died can be recognised when it comes twice.

## Presence at a screen

The sign-in QR of a screen ends with a second code, `#<sign-in code>.<guest code>`, also shown in words.
`screens.redeem` uses it up for an app assigned to that screen. It lives 90 seconds, changes every minute,
ends when the screen leaves the page, and neither signs anybody in nor touches the sign-in of a student.

## Signing keys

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
