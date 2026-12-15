# School 21 data gateway

The portal exposes selected School 21 Open API v1 reads to a signed-in, verified
21ID session under `/api/school`. Configure `SCHOOL_API_TOKEN` with a server-side
School 21 bearer token; provisioning and rotation are the operator's responsibility.
The token is never returned to clients. Requests go only to the fixed HTTPS host
in the supplied OpenAPI document. Calls are rate-limited per student through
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
`projects`, `points`, `logtime`, `feedback`, `experience-history`, `courses`,
`coalition`, and `badges`. The login is resolved from the active verified session,
never from a request parameter. Projects, experience history, and courses accept
bounded pagination. Projects and courses default to 10 results and accept a
`status` filter. Experience history defaults to 50 results. Logtime accepts an
ISO date in `date`. The detail routes `/me/projects/{id}` and `/me/courses/{id}`
are also available.

Coverage of all 25 upstream operations:

- Signed-in students: campuses, campus coalitions, campus clusters; sales, project
  and course catalog details; and participant profile, workstation, skills,
  projects, project detail, points, logtime, feedback, experience history,
  courses, course detail, coalition and badges for their own account.
- Global administrators only: project, coalition and campus participant lists,
  cluster map, graph and events. Events include organizer logins, and the graph
  is not sufficiently classified as public. Events require timezone-qualified
  `from` and `to` and accept a `type` filter. These six operations also require
  `SCHOOL_PRIVILEGED_READS=true`; it defaults to false. Every authorized attempt
  creates a `school.read` admin audit record without student identifiers or
  response data. Lists are limited to 100 records per request.

All operations in the supplied schema are GETs. No privileged upstream write,
arbitrary proxy, or upstream token endpoint is exposed. Swagger query filters and pagination are supported, with limits capped at 100
per request.
