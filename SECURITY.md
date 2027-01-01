# Security

Report privately to Alex Sayfi at alex@sayfi.uz. Include affected version, impact and a minimal reproduction with synthetic accounts. Do not post login proofs, cookies, profile data, QR codes or tokens in issues.

Protect .env and .telegram.env. Telegram verification keys can forge logins. Rotate compromised keys and invalidate web_devices. Do not log authorization headers, Mini App data, launch hashes, request bodies, signed image URLs or OAuth callbacks. Use a dedicated storage key and audited, restricted access to the management command.

The two SHA-256 operations in web21/keys.py implement Telegram's required [Mini App](https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app) and [Login Widget](https://core.telegram.org/widgets/login-legacy) verification key derivations. CodeQL categorizes the interactive bot-token input as a password. These operations do not store a password hash. Changes to either derivation require review and protocol tests.

Keep login videos, face vectors, one-use links, QR fragments, cookies and photo tickets out of logs and tracing. The portal's Secure HttpOnly session cookie is a random bearer value. Mongo stores only its SHA-256 digest. CodeQL flags the cookie write in sessions.py as cleartext storage. Require HTTPS and rotate sessions after new proof. A URL challenge may suppress automatic Telegram login on the sign-in page. All protected APIs independently require a verified session and OAuth completion additionally checks the bound browser and challenge.

CodeQL also reports py/clear-text-storage-sensitive-data for the five Set-Cookie writes in web21/hardware.py (lines 168, 298, 355) and web21/sessions.py (lines 559, 776). Each value is a fresh 256-bit `secrets.token_urlsafe(32)` opaque bearer, sent only to its own browser as a Secure HttpOnly `__Host-` cookie. Mongo and auth-api receive only SHA-256 digests of it (alone or bound to the poll secret, or to the account and scan), so the alert is a protocol false positive: a cookie must carry the raw value.

py/cookie-injection at web21/signin.py line 66 is the OAuth state, PKCE verifier and nonce. They are either fresh random tokens or the browser's own `__Host-21oauth` cookie written back to it, and only when it fully matches three 43-character word-character groups joined by dots, which admits no cookie separator or control character. A `__Host-` cookie can be set only by this origin over HTTPS.

py/cookie-injection and py/clear-text-storage-sensitive-data at web21/telegram_signin.py line 130 are the `__Host-21tg` browser cookie: a fresh 256-bit random value, or the same browser's cookie written back only when it is exactly 43 URL-safe characters. Mongo stores only its SHA-256 digest.

The CI gate matches these findings by rule, file SHA-256 and line only; any edit to one of these files fails the gate until it is reviewed again.
