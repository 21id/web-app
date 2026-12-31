# Physical issuance and applications

This guide describes the local implementation. It does not authorize deployment, real payments, Telegram delivery, production data changes or credential exports. API shapes come from the FastAPI response models; `/api/openapi.json` is the generated contract.

## Student order and pickup

Ordering is not open to students: no offer document exists yet and live payments are off. Digital-card activation is independent of a physical card.

1. The series link, `/physical?series=<SERIES_ID>`, shows the series, price, places left, deadline and offer link before sign-in (`GET /api/issuance/series/{id}`; a draft answers `404 series_not_found`). States are `draft`, `open`, `full` and `closed`.
2. The student adds a card photo, separate from the profile photo, cropped to 3:4 and at least 600×800 (`PUT /api/issuance/photo`; `422 photo_too_small` or `photo_wrong_shape`), and sees a preview. The document number is assigned after payment.
3. One button sends `POST /api/issuance/orders` with the pickup campus and the accepted offer version. It creates the application, reserves a place and opens the payment; an open order of the same series is returned instead of a new one. A verified linked account is required. Read the externally supplied offer and accept its exact version. Operators must supply their own approved legal document; this guide supplies no offer text. The URL must be HTTPS, without credentials or fragment, and contain the immutable version as a complete path segment. Series terms have no update route. Orders retain their accepted URL and version.
4. The order reserves capacity transactionally. `price_tiyin` is an integer taken from the series, not the browser or merchant item configuration; divide by 100 for UZS. A fiscal receipt item uses that same price and quantity 1.
5. Complete payment at the returned HTTPS checkout link. Returning to the page or selecting **Refresh** verifies payment with the provider; a browser redirect alone is not proof of payment. After confirmed payment, the order exposes the provider payment/receipt page at `https://checkout.multicard.uz/check/<PAYMENT_UUID>`.

If creation is uncertain, the order remains reserved with an unknown payment state. Do not create a second payment: reconciliation must resolve the original request. Receipt links and payment identifiers are not authentication credentials.

An unpaid order can be cancelled, which returns its place in the series. `can_cancel` says whether the student may do it, `expires_at` when a still unpaid order is cancelled, and `needs_refund` that money arrived after cancellation. See [card orders](operations.md#card-orders).

The order page shows a timeline: ordered, paid, photo, printed, handed over.

### Photo review

A new order has `photo_status: "pending"`, and every change of the details sets it back. An operator approves or rejects a paid, unprinted card with `POST /api/admin/issuance/orders/{id}/photo`. A rejection needs a reason, keeps the order and payment, tells the student, and lets them replace the photo even after the deadline. Printing and the export need `approved`. An order without a status (made by the removed `POST /api/issuance/checkout`) counts as `pending`: it is printed only after an operator approves it. Cards already printed or handed over are not changed.

### Series and fulfillment

`POST /api/admin/issuance/series/{id}/open` opens the link without a message and `.../close` stops new orders. `announce` also opens a series and messages the audience once; `GET .../audience` counts it first, and `announce` with another `expected` number answers `409 audience_changed`. Messages about orders and announcements carry only identifiers: the bot words them when it sends and links to the order page.

`POST /api/admin/issuance/orders/bulk` moves up to 100 orders to one status, each in its own transaction. `POST /api/admin/issuance/series/{id}/print-export` returns a zip of `cards.csv` and photos, 100 approved paid cards at a time (`X-Next-After` continues). It needs a recent sign-in and a passed details deadline, and is audited.

Approve photo/name changes before the series deadline. Fulfillment proceeds `paid → bought → printed → delivered`. An operator prepares the physical UID while the order is bought and completes Vault binding before printing. Printing is blocked until the deadline has passed and provisioning is complete. The UID is published in order responses only at printed/delivered; preparation is not publication. Delivery does not activate a credential or change digital-card state. Pickup is restricted to the campuses offered by that series, not arbitrary delivery addresses.

## Merchant configuration and safe local work

Keep `MULTICARD_LIVE_ENABLED=false` locally. Enabling it constructs the live provider adapter and starts payment reconciliation; it is not a sandbox switch. The adapter follows the Rahmat static-store protocol at Multicard and validates returned store, amount, method, payment UUID and checkout host. Uzum is the default enabled checkout method; accepting `payme` in a request model does not enable it in the running service.

For a separately authorized merchant environment, configure:

- `MULTICARD_STORE_UUID`: canonical merchant store UUID.
- `MULTICARD_STORE_ID`: matching positive numeric store ID.
- `ISSUANCE_FISCAL_NAME`, `ISSUANCE_FISCAL_MXIK`, `ISSUANCE_FISCAL_PACKAGE_CODE`: merchant-approved fiscal item metadata. Missing metadata disables checkout. Do not invent fiscal classifications.
- `AUTH_INTERNAL` and the separate server-only `ISSUANCE_PORTAL_TOKEN` for the private key bridge; configure the corresponding issuance token and Vault connection on auth-api. These values never belong in frontend configuration.

Use disposable local Mongo with transaction support and synthetic users, orders, portraits and payment responses. Keep bot/outbox delivery workers disconnected from real Telegram credentials. Existing synthetic coverage lives in `tests/test_issuance.py`, `tests/test_issuance_keys.py`, `tests/test_physical_applications.py` and `tests/test_app_notifications.py`; frontend interaction coverage is under `frontend/src/pages/`. Running a live checkout is not a local smoke test.

## Artwork

Card artwork is editable SVG source: `frontend/public/card-front.svg` and `card-back.svg` are public assets; the live card renderer imports `frontend/src/assets/isic-front.svg` and `isic-back.svg`. Preserve renderer field hooks when customizing live templates. Keep SVGs self-contained, without scripts or external tracking/resources. A changed public SVG does not automatically update a separately imported live-card template.

## Applications, templates and identifiers

Register applications with a plain DNS domain, HTTPS website and callback. The callback must start with `https://<DOMAIN>/`, without credentials, fragments, whitespace or reserved OAuth response query parameters such as `code`, `state` or `error`. Request unique permission names including `openid`; the server validates them against the permission catalog and required permissions. Hosting/subdomain fields request manual fulfillment, not automatic DNS provisioning.

Keep identifiers distinct:

- Application `id`: registration UUID, used by `/api/apps/{app_id}/…` management routes.
- Production `client_id`: the approved OAuth client; the isolated `test_client_id` is not interchangeable with it.
- Template `id`: notification-template UUID, separate from `app_id`.
- Physical application ID: Mongo ObjectId string; order and series IDs are UUID strings.
- Student document number and physical UID: printed/card identifiers, not OAuth subjects or access tokens. A new unpaid application must not be treated as an issued numbered credential.

Use the app's sandbox token to obtain synthetic `/api/test/userinfo` data. Tokens last one hour and regeneration replaces the previous token. Do not paste them into tickets or screenshots. Sandbox tester invitations are a separate flow: they target a different registered, verified student with Telegram, expire after seven days and are rate limited. Do not send real invitations during local testing.

An approved application owner can submit and list notification templates at `/api/apps/{app_id}/notification-templates`. Templates start pending; operators approve, reject or revoke them, and must give a reason for the last two. The owner sees the reason and may send a corrected template that names the old one in `replaces`. An operator can also write a template for an app at `/api/admin/apps/{app_id}/templates`; it is approved at once. Only literal `{{identifier}}` substitutions are accepted, not expressions, loops or markup execution. Declared fields must exactly match placeholders. Each send must supply exactly those fields with the approved scalar types, string lengths and finite numeric bounds; extra fields, missing values and invalid types fail validation.

Sending uses `POST /api/app-notifications/send` with an active bearer issued to the approved production client **and its owner subject**. A portal session, arbitrary client token or tester token is insufficient. Supply `template_id`, recipient nickname, `values` and a UUID `idempotency_key`. Reuse the key only for an identical request; changing its payload returns a conflict. Accepted means accepted for processing, not delivered. Unknown, unverified, blocking or quota-limited recipients deliberately receive the same accepted response. Current limits are 100 notices per app/day and 3 per app/recipient/day.

App messages are on by default. The student turns them off in the portal or the bot (`app_messages: false` through `PATCH /api/app-notifications/preference`); an earlier `app_invites_opt_in: false` still counts as off. Sending to such a student answers `409 recipient_refused`, also for `/api/v1/messages` and mini-app `messages.send`: do not retry, and offer another way to reach them. The refusal uses no quota, but after 60 refused sends in an hour the app gets `429 rate_limited` with `retry_after`. This preference does not affect the student directory, which has no opt-in: signed-in students see nickname, campus, wave, core/intensive, tribe and photo of verified searchable students, and contacts only as the owner shares them (see [community features](community-features.md)). It never exposes email, Telegram ID or internal user IDs; revoking verification removes a student from it. Never scrape rosters or use accepted notification responses to infer membership.

## Narrow access and key handling

Use separate bot, portal and auth-service identities. Grant Mongo privileges to explicit collections, not database-wide roles or a `web_*` wildcard. Additive startup indexes are not a data migration. See the existing [Mongo permissions table](operations.md#mongo-permissions) for the complete portal baseline; issuance adds `find`, `insert`, `update`, `createIndex` on `web_issuance_series`, `web_card_orders`, `web_delivery_outbox`, `web_app_notice_templates`, and `find`, `insert`, `update` on `web_app_notice_requests`, `web_app_notice_quotas`. Preserve existing `physical_cards`, counter and audit permissions required by allocation. These grants do not grant direct Vault access or Telegram sending.

Keep Hydra admin and auth-api private. Browser mutations retain `X-21ID: 1` and existing account/operator controls; the bearer-send exception is exactly the notification-send endpoint. Request minimal OAuth scopes and disconnect an individual client when no longer needed. Consent revocation cannot recall data already shared with that client.

Vault owns card key material. The portal stores only references, never raw keys. Prepare/bind calls require the dedicated private issuance credential and a paid order in the allowed state. Reveal and encrypted backup additionally require a global operator and school-email/Telegram reauthentication within five minutes. Both services audit these operations without key material; responses use `no-store`/`no-cache`.

Reveal is an exceptional plaintext operation, not a routine diagnostic. Never log, screenshot, copy to chat, persist in the portal or export real keys during local development. Backup covers the paginated card-only Vault namespace `<MOUNT>/21id-original`, including existing cards there; it is not filtered to the current issuance series or a general Vault/database export. Use a page limit of at most 100, the storage adapter's bound. It encrypts each page with AES-256-GCM and wraps the generated key with RSA-OAEP-SHA256; the supplied public RSA key must be at least 3072 bits. Keep the private key outside the service and retain the returned cursor for the next bounded page. Encrypted backup permission is not permission for unrelated secrets or namespaces.

## Guarded legacy-number cleanup

There is no startup migration or HTTP cleanup endpoint. `web21.physical.legacy_unpaid_numbers` produces a read-only proposal; `unset_legacy_numbers` defaults to dry-run and accepts explicitly reviewed IDs. It only considers production-state legacy applications with number fields, no protected UID/key/payment markers and no associated order. Paid, provisioned, ambiguous and order-associated records are retained.

On a disposable local database only, run the operator command from `web-app`:

```sh
uv run python -m web21.manage legacy-physical-numbers
```

The default is read-only: it creates no indexes and prints only the eligible aggregate count and candidate ObjectIds, never number values or personal details. Preserve this candidate report for review; do not overwrite it with the apply result. Before any write, take and verify a restorable backup of the local database, retaining the original candidate records and number fields securely. Review the exact candidate IDs and proposed number-field removals against that backup without copying personal data into logs or tickets.

Restrict a second dry-run to the explicitly reviewed synthetic ObjectIds, then apply only that same list with the required confirmation:

```sh
uv run python -m web21.manage legacy-physical-numbers --ids <SYNTHETIC_OBJECT_ID> <ANOTHER_SYNTHETIC_OBJECT_ID>
uv run python -m web21.manage legacy-physical-numbers --ids <SYNTHETIC_OBJECT_ID> <ANOTHER_SYNTHETIC_OBJECT_ID> --apply --confirm UNSET_LEGACY_NUMBERS
```

Do not point this at shared or production data. `--apply` requires both an explicit reviewed ObjectId list and the confirmation string; it never expands the list to all candidates. The command uses timezone-aware Mongo decoding and bypasses index creation in both modes. The transactional write rechecks eligibility and removes only eligible number fields; it does not delete candidate records, reset counters, change credentials or renumber paid/issued cards. Preserve the backup, original candidate report and apply output (eligible count, candidate IDs and modified count). A changed eligibility count requires review, not a broader filter.
