# Key and secret rotation

Secrets live in the deployment's secret manager or protected env files. Never put them in Git, CI, logs or chat.

For every rotation: create the new value on a trusted machine (`python -c "import secrets; print(secrets.token_urlsafe(48))"` for shared secrets), update **every** service listed for it, redeploy them together, check the feature, then revoke the old value. No secret here has a "previous key" fallback except the bot webhook, so expect a short interruption.

Rotate at once after a suspected leak or when someone with access leaves.

| Secret | Set in | Effect of rotation | Check |
| --- | --- | --- | --- |
| Telegram bot token `BOTAPI_TOKEN` | bot | Old token stops working. Also rotate `MINI_KEY` and `WIDGET_KEY`. `TELEGRAM_BOT_ID` stays the same for the same bot. | Bot answers. |
| `MINI_KEY`, `WIDGET_KEY` | web-api (`.telegram.env`) | Telegram sign-in fails until they match the token. | Sign in from the Mini App and the login widget. |
| `WEBHOOK_SECRET_TOKEN` | bot | Keep the old value in `WEBHOOK_SECRET_TOKEN_PREVIOUS` for one deploy, then clear it. | Updates arrive. |
| `AUTH_CHANNEL_SECRET` | auth-api and bot | Messages signed with the old key are rejected; pending approvals are lost. | Push sign-in. |
| `SESSION_SECRET` | auth-api | Open sign-in forms and codes fail. Sandbox subject identifiers change. | Sign in to a test app. |
| `OTP_KEY` | web-api | Email codes already sent stop working. | Email sign-in. |
| `APP_MAIL_KEY` | web-api | Do not rotate: the list of people who stopped app mails is lost, and links in sent mails stop working. | Open a stop link. |
| `FACE_ENCRYPTION_KEY` | web-api | Stored references become unreadable: every student enrols again. See below. | Enrol and sign in with Face ID. |
| `HARDWARE_PORTAL_TOKEN` | web-api and auth-api | Passkeys and ID cards fail while they differ. | Passkey sign-in. |
| `HARDWARE_READER_TOKEN` | auth-api and card readers | Readers fail until updated. | Tap a test card. |
| `HARDWARE_VAULT_TOKEN` | auth-api | Card and issuance key operations stop while invalid. | Read a test card. |
| `ISSUANCE_PORTAL_TOKEN` | web-api and auth-api | Issuance key operations stop while they differ. | Prepare a test card. |
| `TERMINAL_API_TOKEN` | auth-api and terminal server | Terminal sign-in stops while they differ. | Terminal sign-in. |
| `ROOM_IDENTITY_TOKEN` | web-api and smart-device | Door cameras are refused. | Door check. |
| `ROOM_BOT_TOKEN` | web-api and bot | Personal door codes are not issued. | Ask the bot for a code. |
| `S21API_PASSWORD` | web-api, bot | School data reads stop while invalid. | Open a school data page. |
| `SMTP_PASSWORD` | web-api and bot | Email codes are not delivered. | Email sign-in. |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | web-api | Photos do not load or upload. | Open and upload a photo. |
| Multicard credentials | web-api | Checkout and reconciliation stop while invalid. | Provider status in the admin page. |
| `MONGO_URI` password | web-api, auth-api, bot | Add a second database user, switch services, delete the old one. | Health checks. |
| `REDIS_URL` / `REDIS_PASSWORD` | Redis, web-api, auth-api, bot | Restart Redis and services together. Limits and pending messages may reset. | Sign in. |
| App API keys | each provider app | The app owner creates a new key, deploys it, then revokes the old one. | Introspection call. |
| Hydra system secret and database password | Hydra | Follow Ory's rotation guide: **prepend** the new system secret and keep the old one until old tokens expire. | OAuth sign-in. |
| TLS certificates | host proxy | Renewed by the host; no app change. | `curl -I` over HTTPS. |

## Telegram keys

1. After changing the token in BotFather, run `uv run python -m web21.keys` on a trusted machine and enter the token when asked. It writes `.telegram.env` (`MINI_KEY`, `WIDGET_KEY` and the public `TELEGRAM_BOT_ID`) with mode 0600 and refuses to overwrite, so remove the old file first.
2. Store `MINI_KEY` and `WIDGET_KEY` in the secret manager only. `TELEGRAM_BOT_ID` is public; it changes only if you switch to another bot, and the Telegram sign-in button needs it.
3. Redeploy every replica, then delete `.telegram.env` from the operator machine.

## Face ID key

1. Set `FACE_ENABLED=false` in web-api and `FACE_SIGNIN_ENABLED=false` in auth-api, then redeploy. Face sessions end.
2. Remove the old references: `db.web_profiles.updateMany({face_reference: {$exists: true}}, {$unset: {face_reference: "", face_consent_at: "", face_consent_version: "", face_room_at: ""}, $inc: {face_generation: 1}})`.
3. Set the new Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`), turn both flags back on and tell students to enrol again.

## End sessions after a leak

Rotating keys does not end existing sessions. A student can end their own in the portal. To end everyone's:

- Portal: `db.web_devices.deleteMany({})`, `db.web_handoffs.deleteMany({})`.
- OAuth: revoke login and consent sessions for the affected subjects through the Hydra admin API.

Record who rotated what and when, without the values.
