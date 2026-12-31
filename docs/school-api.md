# School 21 data gateway

The portal exposes selected School 21 Open API v1 reads to a signed-in, verified
21ID session under `/api/school`. Configure the `S21API_*` variables with the same
service account, base URL and Keycloak realm as the bot; access tokens are obtained
and refreshed by the server and never returned to clients. XP, level and projects
are not exposed or stored. Calls are rate-limited per student through
Redis, time out after 10 seconds, and reject responses over 2 MB. School API
errors are sanitized. This is a portal session API, not an OAuth resource server;
21ID OAuth tokens cannot use it. Do not add OAuth access without independently
validating audience, subject and narrowly scoped consent.

`GET /api/school/campuses`, `/campuses/{uuid}/coalitions`, and
`/campuses/{uuid}/clusters` expose those catalog operations. Coalition pagination
uses `limit` (0–100, default 50) and `offset` (0–100000, default 0). School
coalitions are not 21ID tribes. `/tribes` lists names and logos of 21ID tribes in
the active student’s campus without their membership lists. `/waves` lists distinct nonempty wave names from
verified 21ID students in the current student's campus; it identifies its source
as `21id-verified-students` and may be incomplete. The supplied schema has no
waves operation.

`GET /api/school/me/{resource}` supports `profile`, `workstation`, `skills`,
`points`, `logtime`, `feedback`, `courses`,
`coalition`, and `badges`. The login is resolved from the active verified session,
never from a request parameter. Courses accept bounded pagination, default to 10
results and accept a `status` filter. Logtime accepts an ISO date in `date`. The
detail route `/me/courses/{id}` is also available.

Exposed upstream operations:

- Signed-in students: campuses, campus coalitions, campus clusters; sales and course
  catalog details; and participant profile, workstation, skills, points, logtime,
  feedback, courses, course detail, coalition and badges for their own account.
- Global administrators only: coalition and campus participant lists,
  cluster map, graph and events. Events include organizer logins, and the graph
  is not sufficiently classified as public. Events require timezone-qualified
  `from` and `to` and accept a `type` filter. These five operations also require
  `SCHOOL_PRIVILEGED_READS=true`; it defaults to false. Every authorized attempt
  creates a `school.read` admin audit record without student identifiers or
  response data. Lists are limited to 100 records per request.

All operations in the supplied schema are GETs. No privileged upstream write,
arbitrary proxy, or upstream token endpoint is exposed. Swagger query filters and pagination are supported, with limits capped at 100
per request.
