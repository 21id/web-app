# Security

Report privately to Alex Sayfi at alex@sayfi.uz. Include affected version, impact and a minimal reproduction with synthetic accounts. Do not post login proofs, cookies, profile data, QR codes or tokens in issues.

Protect .env and .telegram.env. Telegram verification keys can forge logins. Rotate compromised keys and invalidate web_devices. Do not log authorization headers, Mini App data, launch hashes, request bodies, signed image URLs or OAuth callbacks. Use a dedicated storage key and audited, restricted access to the management command.

The two SHA-256 operations in web21/keys.py implement Telegram's required [Mini App](https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app) and [Login Widget](https://core.telegram.org/widgets/login-legacy) verification key derivations. CodeQL categorizes the interactive bot-token input as a password. These operations do not store a password hash. Changes to either derivation require review and protocol tests.

Keep login videos, face vectors, one-use links, QR fragments, cookies and photo tickets out of logs and tracing. The portal's Secure HttpOnly session cookie is a random bearer value. Mongo stores only its SHA-256 digest. CodeQL flags the cookie write in sessions.py as cleartext storage. Require HTTPS and rotate sessions after new proof. A URL challenge may suppress automatic Telegram login on the sign-in page. All protected APIs independently require a verified session and OAuth completion additionally checks the bound browser and challenge.

CodeQL also reports py/clear-text-storage-sensitive-data for the four Set-Cookie writes in web21/hardware.py (cookie value lines 116, 212, 268) and web21/sessions.py (cookie value line 165). Each value is a fresh 256-bit `secrets.token_urlsafe(32)` opaque bearer, sent only to its own browser as a Secure HttpOnly cookie. Mongo holds only SHA-256 digests (or digests bound to it), so the alert is a protocol false positive: a cookie must carry the raw value. The CI gate matches those four findings by rule, file SHA-256 and line only; any edit to either file fails the gate until re-reviewed.
