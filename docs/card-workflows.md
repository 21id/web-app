# Card workflows

Digital cards are issued with a campus-scoped D number. Classic physical card applications get a separate C-prefixed campus serial, and replacements get a new number. Operators review applications through the portal; every state change is written to `admin_audit`.

Automated checks (`.github/workflows/quality.yml`) run the full test suite, including card, physical, hardware, verification and public-profile tests, and build both container images on every push and pull request. Concurrent issuance is checked on a MongoDB replica set in the same workflow.

Device authentication needs `HARDWARE_PORTAL_TOKEN` (at least 32 characters) shared with auth-api. Keep it in the secret manager and never in logs or client bundles.
