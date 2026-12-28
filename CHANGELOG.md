# Changelog

## [Unreleased]

- The Face ID camera check starts by itself, both at sign-in and setup. Consent is asked once, before setup.
- Each portal sign-in step is titled by its method, has one main action and leads back to the other methods; the school email code is sent in one step.
- Face ID signs you in without typing a nickname and asks "Is this you?"; one small head turn replaces four, with an anti-spoofing check. Set up Face ID again to use it without a nickname.
- Sign in to the portal on the same hosted pages as other apps, including Telegram confirmation by nickname and QR. Needs the `21id-portal` OAuth client (`python -m app.register_cli` in auth-api).
- Face ID now asks for four head turns shown as a ring around the face, which fills as you turn and moves on when the turn is seen. Smaller turns are enough, at your own pace.
- Face ID: turns register more easily (especially looking up) and always on the side you turn to, the guide is a circle, a developer mode on this device shows what is measured, and Continue works after signing in to an app with one account.
- Private community join links (`community.21id.uz/<code>`) with campus, wave, nickname, track, expiry and use limits, and per-community join check and warning settings.
- Let students verify their school email again from Face ID setup after their authorization expires or a capture fails.
- Reject exact face capture replays across challenges and expand randomized motion sequences.
- Add authenticated School 21 campus and self-data gateway with a local wave catalog.
- Split owner and administrator management routes and add administrator-only ID card numbering settings.
- Added browser-bound portal sign-in using a passkey on a phone.
- Add portal management for Telegram communities, student identities, OAuth applications, and physical card issuance, with operator audit history.
- Display digital card numbers with D campus codes and assign separate C numbers to Classic card applications and replacements.
- Add school email access, optional Telegram linking, consent-based face provider integration and one-use card proofs.
- Add immediate sandbox registration, scoped test tokens, tester invitations, icons, permission discovery and disconnectable sign-in history.
- Add photo cropping, mobile navigation refinements and interactive digital cards.
- Restored the front and back SVG artwork with dynamic student fields, portraits, barcode and QR.
- Added mobile glass navigation, custom controls and reduced-motion support.
- Added timed sign-in scanning, image upload and manual link review. Students approve or deny each sign-in.
- Added a separate operator command to mark or revoke a security review.
- Added Telegram sign-in, linked accounts, device revocation and OAuth access controls.
- Added profile editing, private photo storage, campus and tribe management, digital cards and public QR pages.
- Added student OAuth application requests, operator review and Hydra client registration.
- Added API and frontend checks, replica-set tests and CodeQL analysis.
- Add an opt-in local face recognition experiment with encrypted references and fresh independent authentication for enrollment; head motion is not certified presentation-attack detection.
