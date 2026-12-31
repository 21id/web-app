# Community features

## Permissions and privacy

- Community permissions are checked on each request. `scope=assigned` limits
  community management to the actor's ownership or assigned portal/Telegram
  manager roles; `scope=global` requires a portal-wide operator. Global operator
  access is distinct from actual community ownership.
- Only global operators manage administrative community groups at
  `/api/admin/community-groups` (GET, POST, PATCH `/{id}`, DELETE `/{id}`). A group
  has `name` (1–100 characters), `kind` (`project`, `campus`, `tribe`, `other`)
  and up to 1,000 unique, existing `community_ids`. These are administrative
  labels, not Telegram groups, memberships or grants of access.
- `visibility` (`public` or `private`) is the only publication switch; see
  [visibility, links and logos](#visibility-links-and-logos). `GET /api/peers/useful`
  requires sign-in and lists the communities the student may see under each assigned
  administrative group's nonblank name, or under the community's nonblank fallback
  `category` (at most 80 characters) when no named group applies. Without either
  label, the community is listed under "Other communities". Lists never carry a
  private link, Telegram ID or member list.
- Signed-in students can search each other; every verified student is listed. Sharing
  settings and blocks govern contacts only. `GET /api/directory` matches a nickname
  prefix, an exact Telegram ID or `@username` (not offered to OAuth apps) or a published name, filters by campus, wave, tribe and `parallel`
  (`core`|`intensive`), and pages with an opaque `after` cursor.
  `GET /api/directory/facets` counts campuses, waves and tribes. Both are
  rate-limited per student. A real name appears, and matches search, only when the
  owner publishes it on the public profile.
- `GET /api/students/{nickname}` adds contacts and profile modules. Telegram
  username is shared with students unless the owner hides it; phone and other
  contacts are private unless the owner opens them. A hidden username is never
  shown; the student is still found. A student the owner blocked sees no contacts and cannot act.
- `POST /api/students/{nickname}/actions` queues `notify`, `request_contact` or
  `share_contact` in `peer_actions` for the bot: one per kind and recipient and 20
  in total per 24 hours. Paused senders are refused.
- `/api/me/contacts`, `/api/me/blocks` and `/api/me/security-events` manage the
  student's own sharing, blocks and history.
- `GET /api/communities/search` searches the communities the student may see by title,
  category and description. `POST /api/communities/suggestions` stores a suggestion for admin
  review, at most 5 per 24 hours.
- `GET /api/peers/chats` returns only the caller's recorded current memberships:
  community ID, title and optional recorded join time. Telegram delivers new
  membership events, not an importable full roster. Old/unobserved memberships
  and join dates cannot be reconstructed; this is not an authoritative Telegram
  roster. Administrative group labels never manufacture membership.

## Visibility, links and logos

| | Public | Private |
| --- | --- | --- |
| In the lists (portal, bot, search) | Everyone signed in | Current members, owner, managers and global operators |
| Campus counts | Counted | Not counted |
| Telegram link | Everyone signed in | Current members, owner and managers |

A community without `visibility` is private. A community the student may not see
answers `404 community_not_found`, the same as an unknown one.

List entries carry `visibility`, `logo_url`, `link` and `url`. `link` is `open` (this
student may read it), `request` (a link exists, but this viewer may not read it) or
`none`. `url` is set only for a public community. A private link is returned by one
endpoint and never appears in lists, search, public pages or audit entries:

| Endpoint | Who | Body |
| --- | --- | --- |
| `GET /api/communities/{id}/link` | Public: any signed-in student. Private: members, owner, managers | |
| `POST /api/communities/{id}/visibility` | Owner or global operator | `{visibility, revision}` |
| `PUT /api/communities/{id}/telegram-link` | Owner or global operator | `{url, revision}`; `url: null` removes it |
| `PUT` / `DELETE /api/communities/{id}/logo` | Owner, manager or global operator | multipart `file` |

`GET .../link` answers `403 community_link_restricted` to a student who sees the
community but may not read its link. A global operator who is not a member or manager
gets the same answer for a private link. The other three answer
`403 community_permission_required` to anyone else. `revision` comes from the
community's detail or the previous change; a stale one answers `409 stale_revision`.

A link is `https://t.me/<username>` or an invite (`https://t.me/+<INVITE>` or
`https://t.me/joinchat/<INVITE>`), otherwise `422 invalid_telegram_link`. A public
community accepts only the username form: an invite there, or making a community with
an invite public, answers `422 private_link_on_public`. Anyone who gets an invite can
join, so give non-members a [21ID join link](#owner-private-join-links), which checks
each student. Making a community private does not revoke a link that was public.

A logo is a JPEG, PNG or WebP up to 5 MB. It is re-encoded as JPEG (transparent areas
become white), stored under `profiles/icons/communities/` and served to signed-in
students who may see the community, at `/api/icons/communities/{name}`.

In Telegram, `/set_join_link` applies the same link rules. Existing communities get
`visibility` from the [community migration](operations.md#community-visibility-and-preferences).

## Owner-private join links

Under `/api/admin/communities/{community_id}/join-links`, GET returns the current
owner's links and jobs, POST accepts `{label, rules}` and returns a queued job
with HTTP 202, and PATCH `/{link_id}` replaces `rules` and/or sets
`enabled=false`. Labels are 1–32 characters, within Telegram's
`createChatInviteLink` name limit of 0–32 characters. Only the current recorded owner
can use these endpoints, including reading invitation URLs; managers and global
operators without ownership cannot. There is no re-enable operation.

Rules contain `campuses`, `tribes`, `waves` and `student_ids` arrays (up to 1,000
values per criterion). All populated criteria must match; values within each
criterion are alternatives. Empty criteria impose no restriction, but the user
must still be verified. Student IDs are Mongo user ObjectIds, not Telegram IDs or
card numbers; tribe values are School 21 coalition identifiers. Campus and wave
values use the recorded campus short name and wave name.

The bot worker consumes durable jobs. Before creation it requires a configured,
active community, a verified linked owner matching the recorded owner, Telegram
`ChatMemberOwner` status for that user, and bot administrator status with
`can_invite_users`. It calls `create_chat_invite_link` with
`creates_join_request=True`. The portal itself needs no Telegram bot token or
permission to send messages. Jobs expose pending/processing/done/failed status;
an ambiguous creation outcome fails without blindly creating a duplicate link.
Do not log invitation URLs.

Approval uses the exact Telegram invitation URL and retains that URL across
registration. After permission checks, the first managed creation attempt sets
the persistent `chat.managed_join_links=true` marker before calling Telegram.
From that point, an absent, unknown or disabled link is denied rather than
falling back to historical chat defaults, even if creation is rejected or its
outcome is ambiguous and no policy was saved. Existing managed policies also
enforce this boundary. Only communities without the marker or managed policies
retain existing core/intensive rules. Disabling
a managed policy denies future requests through it; it neither revokes the
Telegram URL nor removes existing members. This feature does not constrain
manual admission by Telegram administrators.

## Automatic tribe dependencies

`GET /api/school/tribes` resolves the signed-in verified student's coalition from
School 21 `/v1/participants/{nickname}/coalition`, using server-side
the `S21API_*` service account, outbound HTTPS and the existing Redis-backed School API rate
limit. A valid response has a positive integer `coalitionId` and a nonempty
`name`. The portal caches membership for one hour in
`web_school_tribe_memberships`, keyed by Mongo user ID and checked against the
current campus. A missing token, unavailable API, invalid response or missing
verified campus yields no membership when no valid cache is available.

The bot reads only unexpired, campus-matching cache rows for tribe-restricted
links; it does not query School 21 itself. A missing or expired membership fails
closed. Students therefore need a successful portal tribe lookup before using a
tribe-restricted link, and again after expiry. Admin-editable `web_tribes` artwork,
color and legacy `members` lists do not authorize membership. Global operators
manage display metadata through GET/PATCH `/api/admin/tribes`; metadata changes
cannot change the School-authoritative membership.

## Narrow Mongo privileges

Use separate portal and bot credentials and explicit collection resources in the
shared database, never a database-wide or `web_*` wildcard grant. The following
are incremental privileges in addition to existing application permissions:

| Collection | Portal actions | Bot actions |
| --- | --- | --- |
| `web_community_groups` | `find`, `insert`, `update`, `remove` | None |
| `peer_actions` | `find`, `insert` | `find`, `insert`, `update` |
| `user_blocks` | `find`, `insert`, `remove` | `find`, `insert` |
| `community_suggestions` | `find`, `insert`, `update` | None |
| `notification_pauses` | `find`, `update` | `find`, `insert` |
| `web_community_join_links` | `find`, `update` | `find`, `insert`, `update` |
| `web_community_join_link_jobs` | `find`, `insert` | `find`, `update` |
| `web_community_join_requests` | None | `find`, `insert`, `update` |
| `web_school_tribe_memberships` | `find`, `insert`, `update` | `find` |
| `web_tribes` | `find`, `insert`, `update` | None for these features |

Existing portal `chat` read/update permissions cover visibility, links and logos; `user`
and `community_membership` reads cover peer and membership projections. Existing
`admin_audit` insert permission records operator mutations. The bot also needs
`chat` `update` permission to persist the first-attempt managed-link marker, in
addition to its existing chat reads. These features need no collection-drop,
database-admin or broad delete privilege.

Index permissions are separate from the data-action table above. Portal lifespan
runs `cards.indexes`: for these release features, the portal identity needs
`createIndex` on `user`, `community_membership`, `chat`, `web_tribes`,
`web_school_tribe_memberships` and `web_community_join_link_jobs`. It creates:

- `user`: `(is_verified, nickname)`, `(is_verified, telegram_username)`,
  `(is_verified, campus.short_name)` and
  `(is_verified, nickname, _id, search_enabled_at)`;
- `peer_actions`: `(from_user_id, created_at descending)` and `(status, created_at)`;
- `user_blocks`: unique `(user_id, blocked_kind, blocked_id)`;
- `community_suggestions`: `(user_id, created_at descending)`;
- `community_membership`: `(user_id, is_current)`;
- `chat`: `visibility`;
- `web_tribes`: unique `(campus, name)`;
- `web_school_tribe_memberships`: TTL `expires_at` (zero seconds);
- `web_community_join_link_jobs`: `(community_id ascending, created_at descending)`.

Bot migration `m010_community_join_links` needs `createIndex` on exactly
`web_community_join_requests`, `web_community_join_links` and
`web_community_join_link_jobs`. It creates unique `(chat_id, telegram_id)` request
and `(community_id, invite_link)` policy indexes, plus the job
`(status, started_at)` index. Request evidence has no TTL index. These migration
grants do not replace portal lifespan index grants; preprovisioning indexes does
not bypass either startup's index calls. Preserve existing startup/migration
permissions for other collections; do not grant database-wide `createIndex`.
