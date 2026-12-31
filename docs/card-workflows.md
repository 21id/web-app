# Card workflows

Digital cards are issued with a campus-scoped D number. Classic physical card applications get a separate C-prefixed campus serial, and replacements get a new number. A campus number (01-99) never changes. A digital number is D, the three-letter campus code, a space and six digits, for example `DTAS 000001`; older S and A numbers keep their campus and serial and are shown the same way. The random five-digit SPIC is generated once and is not a sign-in factor. ISIC and real names are given by students. Operators review applications through the portal; every state change is written to `admin_audit`.

Automated checks (`.github/workflows/quality.yml`) run the full test suite, including card, physical, hardware, verification and public-profile tests, and build both container images on every push and pull request. Concurrent issuance is checked on a MongoDB replica set in the same workflow.

Device authentication needs `HARDWARE_PORTAL_TOKEN` (at least 32 characters) shared with auth-api. Keep it in the secret manager and never in logs or client bundles.
