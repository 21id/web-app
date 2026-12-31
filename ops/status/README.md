# status.21id.uz

[Uptime Kuma](https://github.com/louislam/uptime-kuma/releases) 2.5.13, pinned by tag and digest.
It has no access to the Docker socket. Data lives in the `uptime-kuma-data` volume.

## Variables

| Name | Required | Default |
| --- | --- | --- |
| `TRAEFIK_NETWORK` | yes | - |
| `TRAEFIK_CERT_RESOLVER` | yes | - |
| `TRAEFIK_ENTRYPOINT` | no | `websecure` |
| `STATUS_HOST` | no | `status.21id.uz` |
| `STATUS_CPUS` / `STATUS_MEMORY` | no | `0.50` / `512M` |

## Start

1. Point the DNS record for `STATUS_HOST` at the server.
2. `docker compose -f compose.yaml up -d` (or deploy it as a compose application in Dokploy).
3. **Open the page immediately.** Until an account exists, anyone who reaches it can create the
   first one. The operator creates the administrator account, with a unique password, and turns
   on two-factor sign-in under Settings -> Security. Nothing creates an account automatically.

## Monitors

Create these as HTTP(s) monitors, 60 s interval, 3 retries, certificate expiry warnings on.

| Name on the page | URL | Expected |
| --- | --- | --- |
| Web app | `https://app.21id.uz/` | 200 |
| API health | `https://app.21id.uz/api/config` | 200 |
| Auth health | `http://<auth-api service>:8000/health/ready` | 200 |
| Sign-in (OIDC discovery) | `https://auth.21id.uz/.well-known/openid-configuration` | 200, keyword `"issuer"` |
| Bot webhook | `https://<bot webhook host>/healthz` | 200, keyword `ok` |
| Docs | `https://<docs host>/` | 200 |
| Rooms | `https://<rooms host>/` | 200 |

`/health/ready` is not published by the web proxy. To use it, attach `uptime-kuma` to the network
of `auth-api` in the Dokploy override; do not publish the endpoint just for monitoring. The same
applies to the bot if its host does not expose `/healthz`.

## Public page

Status Pages -> New status page, slug `default`. Add the monitors above to one group and set the
page's domain name to `STATUS_HOST` so the root address shows it. Do not show monitor URLs or
internal service names on the public page.

## Branding

In **Edit Status Page**:

1. Click the logo and upload [`icon.png`](icon.png), the 21ID logo padded to a square so Kuma does not squeeze it.
2. Paste [`custom.css`](custom.css) into **Custom CSS**.
3. Set **Theme** to Auto, save, and look at the page in light and dark.

## Posting an incident

Open the status page while signed in, choose **Edit Status Page** -> **Create Incident**. Give a
short title, what students will notice, and the time it started; pick the style (info, warning,
danger) and post. Update the same incident as things change, then **Unpin** it when resolved.
Do not include names, tokens, IP addresses or logs.

## Limit

This page runs on the same server as 21ID. If the server, its network or Traefik goes down, the
status page goes down with it and no alert is sent. For that case, add one external check of
`https://app.21id.uz/` from a different provider and keep a second channel (the Telegram channel
or chat) for announcements.
