# Camera sign-in preparation and acceptance

Camera sign-in remains **disabled in production pending validation**. This is a preparation and acceptance plan, not authorization to collect live biometrics, enable a deployment, publish Pages, or change production. Use synthetic fixtures and an isolated local environment for implementation checks. Preserve independent school-email and Telegram sign-in and recovery.

## Relationship to application sign-in

Camera recognition is an optional first-party authentication method, not an OAuth grant, an account-link protocol, or a biometric API for applications. Reuse the existing registered application flow:

1. An approved public client starts Hydra's authorization-code flow with its registered exact HTTPS callback, minimal scopes including `openid`, `state`, an OIDC `nonce`, and an S256 PKCE challenge. Retain the verifier in the requesting client; do not send it to the camera endpoint.
2. Hydra redirects to `/auth/login` with its login challenge. Auth-api establishes the browser binding and offers the portal sign-in handoff. Portal routes and `/auth` share the intended browser origin; portal and auth-api use the same Mongo database and Hydra deployment.
3. If camera sign-in is available, the portal obtains explicit capture consent and starts `POST /api/face/start`. Enrollment/replacement additionally requires the selected account and a sign-in of any method within the last five minutes; this authorization is consumed. The 90-second, browser-bound challenge supplies randomized head movements. `POST /api/face/finish` validates the capture and, for sign-in, compares against the encrypted enrolled reference. For sign-in, a match opens the portal session: enrolled Face ID is a full sign-in method, equal to Telegram. Enrollment alone does not issue an OAuth token.

   `FACE_EMAIL_CODE` defaults to `false`. **In that default, face sign-in is a single factor, and the head-turn challenge is not validated anti-spoofing.** Set it to `true` to also require a school-email code (`POST /api/face/verify`) after a match; this needs SMTP.

   Head turns are named from the person's own point of view. The preview is mirrored, the recording is not; a camera that delivers mirrored frames is not supported. Clips are decoded frame by frame by timestamp, so recordings without duration or seek metadata work.

   While recording, the portal sends small JPEG frames to `POST /api/face/frame` (at most 300 per challenge, 96 KiB each, not stored) so that the ring around the face fills and moves on only when a turn is seen. This is guidance only: `/finish` checks the recorded clip again, at any speed: straight ahead first, then each turn in the asked order, at least 0.09 (sideways, about 13°), 0.03 (up, nose movement plus the widening of the mouth) or 0.05 (down), measured against the plane of the eyes and mouth corners so that moving or tilting a flat picture does not count, from the person's own straight pose in two consecutive samples, with at most two clear turns in other directions, and the same face at every step (similarity of at least 0.30 on the turns). A rejected movement returns and logs `step`, `direction`, `reached` (percent) and `wrong` (count), no images.

   This does not stop a replayed or injected video that happens to match, a deepfake or a video that reacts live, or a video of someone moving the head all around (a matching order among 24 can pass).
4. `POST /api/handoff` creates a 45-second, single-use handoff bound to the login challenge. The browser submits the returned token to `POST /auth/portal/complete`, retaining the original login cookie. Auth-api checks the binding, verified student, and current face enrollment generation before accepting Hydra login with `amr=["face"]`. This handoff token is not an application access token.
5. Hydra runs existing consent and redirects to the registered callback with an authorization code. The client checks `state`, exchanges the code with its PKCE verifier, and validates the ID token's issuer, audience, signature, expiry and nonce. Application access remains limited to approved scopes and the existing claim allowlist.

No new login or linking endpoint is needed. Applications receive **no captures, images, embeddings, enrollment state, similarity scores, or biometric claims/scopes**. Existing first-party profile-photo presentation is separate from camera enrollment and is not an OIDC biometric export. Keep Hydra admin and internal service credentials private. See the "Routing" section of `docs/deployment.md` in auth-api and [application registration](issuance-and-apps.md#applications-templates-and-identifiers).

## Current check (photos, no video)

This section replaces older statements here about recorded clips, four head turns, FFmpeg and tmpfs. Sign-in submits up to 16 JPEG photos with two turns, left and right from a random side with random holds (three at setup). Also required: `FACE_ANTISPOOF`, `FACE_ANTISPOOF_SHA256`, `FACE_ANTISPOOF_WIDE`, `FACE_ANTISPOOF_WIDE_SHA256` (MiniFASNet V2 and V1SE, see `.env.example`). The portal asks for consent once, before setup; choosing Face ID at sign-in opens the camera and starts the check without another question. Without a nickname `/api/face/start` searches consenting students and `/api/face/confirm` asks "Is this you?".

## Terminals and door cameras

Recognition at terminals is **on by default for a new Face ID setup**. The setup screen has a switch, and the portal sends what the student saw as `room` in `POST /api/face/start` with `enroll`. Without `room` (a page without the switch) recognition stays off and the older consent version is recorded. The student turns it off there or later under Settings → Security (`DELETE /api/face/room`; `PUT` turns it on). The explicit choice is stored: the portal starts the switch off after an earlier "off", also after removing Face ID, and replacing the reference does not change the switch. `GET /api/face/room` answers `enabled`, `enrolled` and `choice` (`on`, `off` or `null`).

Students enrolled earlier **without** the switch stay off, because "never turned on" and "turned off" cannot be told apart. The consent version is now 3; enrollments made under version 2 stay valid for sign-in. The default alone opens no door: the operator switch `FACE_ROOM_STANDALONE`, the caller's roster and the head-turn check are unchanged. Default-on recognition uses biometric data, so releasing it is part of the acceptance decision.

### Door cameras that approve on their own

`FACE_ROOM_STANDALONE` is off by default. When on, a door camera that sends frames to `POST /api/room-identity/frame` can approve without a phone. One attempt starts from a face that looks ahead, asks for three head turns in a random order with both sides, expects the face to look ahead again between them (the answer is `idle` meanwhile), and applies the same passive liveness checks as face sign-in to all its frames. The match threshold grows with the size of the roster. A missing model or a failing check denies. An attempt is limited to 25 seconds and 100 frames. Every attempt that is not approved starts a 5-second cooldown for the camera and the matched student. A wrong turn, a replayed frame or a failed liveness check doubles the student's wait each time, up to 5 minutes; an attempt that was only abandoned never does. A blocked student's attempts on other cameras end too. Cooldowns are held in memory and end with an API restart.

**Before you turn it on, test it with the real door camera** against presentation attacks and with real students, and check which way `left` and `right` go on that camera. These checks are not certified presentation-attack detection. Keep the switch off unless the test passes.

A terminal that asks about one named student calls `POST /api/room-identity/resolve` with `Authorization: Bearer <TERMINAL_TOKEN>` (no `X-21ID` header) and `{"nickname": "<NICKNAME>", "purpose": "face", "app_id": "<CLIENT_ID>"}`; `app_id` is optional. Success returns `{subject, nickname}`.

| Answer | When |
| --- | --- |
| `404 student_not_found` | No verified student with this nickname |
| `403 student_blocked` | The student blocked this app (needs `app_id`) |
| `409 face_not_enrolled` | Face ID is not set up |
| `409 face_recognition_refused` | The student turned recognition off |
| `429 rate_limited` | Over 10 checks a minute for one student or 120 in total; wait `retry_after` seconds |

Do not show the reason on a shared or public screen: the person there is not identified, so
it would tell a stranger about another student. The 21ID terminal service answers one neutral
note for every refusal ("Camera check-in is not available for this booking. Scan the QR.");
terminal developers should do the same. The device firmware that displays it is not released.

A group scan (`POST /api/room-identity/frame` over a roster) never says why someone was not recognised: it answers `idle` or `denied` as before. Naming the reason there would identify a passer-by who refused.

## Preparing the local runtime without activating production

The configuration is declared in `web21/config.py`; readiness and decoding are in `web21/face_engine.py`. Leave `FACE_ENABLED=false` until the applicable acceptance decision. Provision these prerequisites in the isolated candidate environment:

- Obtain the YuNet detector and SFace recognizer ONNX files from the [OpenCV Zoo upstream](https://github.com/opencv/opencv_zoo). Record the exact upstream revision, provenance, redistribution/use licenses and independently verified SHA-256 digests. A digest computed only from an untrusted downloaded file is not provenance verification. Mount the approved files read-only and configure `FACE_DETECTOR`, `FACE_RECOGNIZER`, `FACE_DETECTOR_SHA256` and `FACE_RECOGNIZER_SHA256` to match those exact artifacts. No runtime model downloads or public model-upload endpoint are needed.
- Store a dedicated Fernet key as server-only `FACE_ENCRYPTION_KEY` under approved secret custody. Never place it in frontend configuration, logs or fixtures. Loss or rotation requires a reviewed reference/re-enrollment and replay-protection plan, not silent fallback.
- Set `FACE_THRESHOLD` only from independently reviewed calibration; the accepted range is greater than zero and at most one, not a recommended operating point. Do not copy an arbitrary threshold from a demonstration.
- Provide a Linux **tmpfs** directory owned by the app's effective UID with mode **0700**. Select it through the process temporary-directory configuration (for example `TMPDIR`) before Python starts. Both Starlette multipart spooling and OpenCV decode input must resolve there. Disk-backed `/tmp`, a directory owned by another UID, or permissive modes do not satisfy readiness. Budget tmpfs capacity and memory together; enforce container limits and approved swap policy. Do not persist this mount, include it in backups, or expose it through the web server.
- Ensure OpenCV has its FFmpeg backend and that the actual container supports the accepted WebM VP8/VP9 and MP4 H.264 captures. Startup checks the threshold, temporary storage, key, digests, backend and model loading. The application lifespan must invoke `face.initialize(settings)` in each worker; configuration alone is not readiness. A failed readiness check must leave other sign-in methods operational.

### Failures, retries and limits

Every `/api/face/*` failure is `{code, message}` (`detail` repeats `message`), with `retry_after` when waiting helps. A failed `/finish` may include `retry: {id, directions, expires_at}`: record again against the same challenge, up to three captures. Enrollment authorization is consumed only by a successful enrollment. Unknown and unenrolled nicknames get a normal challenge and the same `not_verified` answer as a mismatch.

Sign-in asks for two turns (left and right) and enrollment for three, from a random side. Within 15 minutes, challenge starts are limited to 6 per nickname and IP and 40 per IP, and failed captures to 5 per nickname and IP and 20 per IP. Captures judged `not_verified` are also limited to 20 per nickname in an hour; invalid uploads never count against the nickname alone. The limits block face sign-in only. They slow down redrawing challenges to fit an old recording; they do not detect one. Security history records reason codes, never scores, images or embeddings.

The implementation admits one capture per worker, bounds video bytes to 12 MiB plus 64 KiB multipart overhead, validates codec and frame size before frame reads, decodes at most 1500 frames, and rechecks frame dimensions before inference. Anonymous decode storage is reclaimed on worker exit. These measures **do not bound FFmpeg probing or native decompression**. Before any activation, independently verify decoder isolation, hard CPU/memory/process limits, ingress size/time limits, cancellation behavior, crash cleanup and aggregate multi-worker resource use in the actual container. Do not treat request cancellation as proof that native work has stopped.

## Liveness, calibration and custody are separate gates

**Measured in simulation (targets missed).** `scripts/face_eval.py` on LFW, 20 faces per attack on a held-out half, before → now with left/right prompts and the shipped limits: printed photo 10 → 8 of 20 (target at most 1); replay of exactly the asked prompts 11 → 10; replay of other prompts 0 → 0; still photo, face swap and two faces 0 → 0; clean rendered 3D head 11 → 10 (hair over the forehead 15 → 14), which is both the genuine stand-in and a mask. Limits chosen on the other half (`FACE_LIVE_MEAN=0.8`) give print 7 and head 9 and are not the default. Matching at 0.45: false accept 1.7e-05, false reject 0.75 % clean and 4.71 % with hair. No physical spoof or real webcam user was measured, so sign-in by face alone is **not validated**, and a screen also asks for an approval in Telegram unless an administrator turns that off. Details: the Face ID security page.

Randomized head movement is a basic motion challenge, **not independently validated presentation-attack detection**. Startup readiness, matching accuracy and liveness are three different questions. Require an independent presentation-attack assessment and a separate held-out recognition/calibration assessment; neither can be replaced by synthetic endpoint tests or successful model loading. Do not describe camera sign-in as certified, phishing-resistant or as a second factor on this evidence. On a known browser nothing else backs up a face match (elsewhere Telegram approval follows), so include that in the acceptance decision.

Before any separately authorized evaluation involving consenting people, agree on enrollment consent, purpose, accessibility alternatives, retention/deletion, withdrawal, incident response and reviewer access. Predefine false-accept/false-reject and presentation-attack acceptance criteria, confidence intervals and sample sizes. Report results by demographic group, device, lighting and accessibility needs, with an independent held-out set and no threshold tuning on that set. Missing evidence or failed criteria means camera stays disabled; do not relax a criterion after seeing results.

Captures are locally processed and discarded, but that does not mean no biometric-related data persists. Profiles contain the encrypted reference embedding, consent timestamp and consent version. `web_face_captures` keeps keyed capture digests for 90 days to reject identical re-uploads. Failure counters in Redis hold the nickname and a hashed IP for at most one hour. `FACE_ENABLED=false` also ends portal sessions opened with a face. This is not general liveness protection. Review digest retention and backups explicitly. Revocation removes the reference and invalidates associated face authentication authority through enrollment generation and session/handoff controls. Verify the current guards end to end rather than assuming configuration disables existing sessions.

Disable request-body logging and capture/embedding/score output across proxies, application logs, tracing, crash reporting and support tooling. Never publish biometric fixtures or place them in public assets, OAuth claims, API examples, screenshots or tickets. Review swap, core dumps and backups as well as database encryption. Preserve non-camera recovery without enrolling or exporting biometric material.

## Test and independent acceptance plan

Run only separately assigned focused checks; this document does not authorize live biometric collection or production tests.

| Check | Required evidence |
| --- | --- |
| Startup and disabled behavior | Synthetic/local checks show missing or mismatched models, bad key/threshold, wrong temp ownership/mode/filesystem and absent backend fail closed. Disabled finish is rejected before multipart parsing; email/Telegram still work. Confirm lifespan initialization per worker. |
| Capture boundary and resource safety | Exercise bounded synthetic clips for supported codecs, malformed metadata, byte/dimension limits, concurrent admission and cancellation. In the target container, measure hard resource limits, ingress timeouts, tmpfs exhaustion handling and crash cleanup without logging captures. Existing focused coverage includes `tests/test_face_engine_limits.py`; passing it alone does not validate codecs or native decoder isolation. |
| Consent and enrollment authority | Exercise consent refusal, wrong selected account, stale/consumed sign-in authorization, replacement, expiry and replay. Confirm reference encryption and no persistent raw captures. |
| Revocation and emergency disable | Exercise enrollment-generation races, revoked references, pending handoffs, existing face device memberships and already-issued portal sessions. A disabled camera must not authorize a new face handoff or its completion. Inspect the current implementation of both services; a processing switch alone is not proof of authority revocation. Separately define the policy for already-issued OAuth grants; revocation cannot recall data already shared. |
| OIDC integration | With a synthetic account and registered local client, exercise authorization code + S256 PKCE through portal handoff, consent, callback and token validation. Reject wrong browser/challenge, expired/reused handoffs and invalid PKCE. Verify discovery issuer against the configured public URL, exact callbacks, minimal scopes, and absence of biometric material from tokens/UserInfo. Mongo/Redis readiness alone is not issuer availability evidence. |
| Independent acceptance | Archive signed provenance/license and custody review, presentation-attack report, held-out calibration report with predefined criteria and subgroup confidence intervals, accessibility/recovery review, retention approval and actual-container resource/security evidence. An authorized owner records the acceptance decision before any activation. |

No checks, independent acceptance, Pages publication or production activation are asserted by this guide. Keep production disabled until all evidence and explicit deployment authorization exist.
