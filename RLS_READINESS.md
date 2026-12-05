# Pagetrail RLS Readiness — Task 02B.1

## Status and scope

This is a pre-migration design and verification report. It does not enable
production RLS, change production data or roles, create migration 006, or
provision a production connection. The production-facing schema evidence here
is the checked-in baseline and migrations, not a live production query. A
read-only production owner-count audit is still required before a data
backfill is approved.

The schema review used `backend/alembic/versions/001_existing_production_baseline.py`
and revisions 002–005 together with `backend/app/db/models.py`. The baseline
records production-era application tables and RLS enabled on `users`,
`conversations`, `chat_messages`, `long_term_memory`, and `rag_documents`, but
without policies. Revisions 002–005 describe the newer organization, project,
integration, GitHub-sync, and agent tables; these are not evidence that those
revisions have been applied to production.

## Authentication bootstrap design

### Decision

Use narrowly scoped, schema-qualified `SECURITY DEFINER` routines for
pre-authentication operations rather than granting the runtime role direct
access to `users` while RLS is active. The routines are an input to a future
reviewed migration; they are not installed by this task.

The intended interface is:

1. A password lookup keyed by exact username returns only `id`, `username`,
   and the stored PBKDF2 hash to the trusted backend. The backend continues to
   call the existing `_verify_password` implementation; no password-hash
   algorithm or verification behavior changes.
2. A password-user creation routine accepts the backend-generated PBKDF2 hash
   and username, and returns only the new user ID and username.
3. One Google-account resolution routine takes only the verified Google
   subject and normalized verified email. It performs subject lookup,
   verified-email linking, or insertion atomically, generating a collision-
   safe username inside the definer routine, and returns only the user ID and
   username. It does not return a password hash or credential secret.
4. Once a user ID is returned to the trusted backend, normal organization
   bootstrap proceeds under that transaction's user identity. Authenticated
   `/me` access remains ordinary self-row access under RLS.

This keeps account enumeration and authentication secrets inside the trusted
backend path, avoids a generic users-table read/write policy, and avoids
time-of-check/time-of-use races in Google account linking. Signup and Google
registration remain transactional, including personal-workspace creation.
Public HTTP responses remain the existing `TokenResponse` and
`UserResponse`; neither exposes password hashes.

### Definer and privilege requirements

The future SQL must:

- Set a fixed `search_path` (for example `pg_catalog, public`) on every
  definer routine and still schema-qualify every table, sequence, and helper
  reference (for example `public.users`).
- Avoid dynamic SQL and accept only the arguments needed by the operation.
- Revoke routine execution from `PUBLIC` and grant `EXECUTE` only to the
  approved runtime role; do not grant anonymous table privileges.
- Revoke direct runtime `SELECT`, `INSERT`, `UPDATE`, and `DELETE` on
  `public.users` except any explicitly reviewed authenticated self-service
  operation. Never grant runtime schema `CREATE`.
- Use a dedicated `NOLOGIN` routine-owner role with only the required
  `users`/sequence privileges. Because the users table is intended to use
  `FORCE ROW LEVEL SECURITY`, this owner must be able to perform the limited
  bootstrap operations despite RLS (a narrowly granted `BYPASSRLS` role is a
  tradeoff). It must not be a member of the runtime role, and the runtime role
  must not be able to `SET ROLE` to it. Do not use a superuser as the routine
  owner.
- Keep error messages and return values generic enough not to disclose
  password hashes, whether a password matched, or unrelated account data.

The dedicated `BYPASSRLS` definer is a high-impact component: SQL injection
could invoke its callable routines with attacker-chosen arguments, and a
mistakenly broad routine or grant could become an RLS bypass. Keep the
interface small, review the exact function owner/grants, test the functions
as the runtime role, and rate-limit public authentication endpoints. A
separate authentication database role is an alternative, but adds credential
and pool management and must not become a general users-table path.

### Implementation boundary

The existing routes still query `User` directly before authentication. Those
queries must not be considered RLS-ready. This task deliberately does not
switch them to routines without installing those routines: doing so before
their DDL is deployed would break signup/login. The code and grants therefore
remain a migration-006 blocker rather than a partially deployed bootstrap.

## Identity propagation security assessment

`app.user_id` is set with a bound parameter by the trusted backend after it
verifies the Pagetrail HS256 JWT and its positive integer `uid`. SQLAlchemy
sets it transaction-locally when a transaction starts; RAG sets it in its
transaction; the LangGraph pool sets it inside the checkpoint transaction.
The RLS identity source is an application assertion, not a PostgreSQL
cryptographic credential.

PostgreSQL custom settings are not an authentication boundary. A client able
to issue arbitrary SQL as the runtime role can generally set a custom GUC such
as `app.user_id` itself. Transaction-local scope prevents leakage after
commit/rollback; it does not prevent deliberate impersonation inside a
transaction. The mechanism does help contain missing application-level
filters and ordinary queries, but it does not make arbitrary SQL safe.

| Threat | Assessment and required controls |
|---|---|
| Missing owner filter in an application query | RLS can deny rows if every table has a correct policy and missing/empty identity evaluates to no rows. Test SELECT and write paths under the real non-owner runtime role. |
| Untrusted user input | Never accept the database identity from request fields, query parameters, RAG metadata, or client-supplied thread IDs. Derive it only from a successfully verified JWT; bind SQL values and validate resource ownership/parent relationships. |
| SQL injection / arbitrary SQL | A successful injection running arbitrary SQL as the runtime role may set `app.user_id` and impersonate another user. Use parameterized ORM/Core queries, prohibit user-controlled SQL and unsafe string interpolation, constrain the runtime role to explicit grants, and add normal injection detection/testing. If arbitrary SQL execution is in the threat model, this GUC design alone is insufficient: use per-principal database credentials or a DB-verifiable signed identity/context whose signing secret is unavailable to the runtime SQL role, with the verifier callable only through a tightly scoped interface. |
| Runtime role compromise | Keep it non-superuser, `NOBYPASSRLS`, non-owner of protected tables, without schema `CREATE`, and without membership in migration or definer-owner roles. Separate migration and runtime credentials. |
| Checkpoint ID spoofing | Keep checkpoint threads server-generated with the user prefix and validate the parent conversation too; do not treat a client-provided thread name as authorization. |

No cryptographic verification is provided by `SET LOCAL` or by the custom
GUC itself. This is a deliberate trust boundary assumption that must be
accepted in the threat model.

## Existing ownership and backfill/exclusion plan

### Schema findings

- `conversations.user_id`, `chat_messages.user_id`, and
  `long_term_memory.user_id` are nullable. `long_term_memory.thread_id` is
  also nullable. The baseline has no `owner_id` column on `rag_documents`;
  it has a non-null `thread_id` and ownership must be derived through
  `conversations.thread_id -> conversations.user_id`.
- The migrations do not establish production row counts for null or orphaned
  owners. Do not infer zero ownerless rows from non-null constraints on newer
  tables. Current counts must be obtained by a read-only audit against the
  reviewed production schema before any backfill.
- `organizations.created_by`, `organization_members` keys, `projects` owner
  and organization keys, project membership keys, and required child project
  keys are non-null in the newer schema.
- `tasks.assignee_id`, `tasks.milestone_id`, `agent_runs.project_id`,
  `agent_schedules.project_id`, `audit_logs.project_id`,
  `integration_install_states.project_id`, and `github_sync_runs`' optional
  project/actor references are nullable. These represent optional
  relationships, not permission to fall back to organization-wide access.
- `integration_repositories` links an integration connection and a project,
  but has no database constraint proving that both belong to the same
  organization. `agent_runs` and `agent_schedules` likewise have independent
  organization and optional project references. `agent_artifacts` has a run
  and project reference with no same-project constraint.
- GitHub sync records inherit through `github_repository_sync_states ->
  integration_connections`; sync state itself has no project key. Runs may
  reference an integration repository, but that reference is optional.
  `github_pull_request_reviews` references a PR and a sync state separately;
  the schema does not enforce that they match.
- Agent child records inherit access through `agent_runs`. In particular,
  event and approval rows have no direct organization/project owner.
- LangGraph checkpoint tables have no user foreign key. Checkpoint ownership
  must be resolved from the server-generated `thread_id` and its conversation
  parent. `checkpoint_migrations` is global metadata and is not runtime data.

### Backfill and exclusion sequence

1. Run read-only counts for NULL owners, parentless rows, and conflicting
   owner/parent pairs in `conversations`, `chat_messages`,
   `long_term_memory`, and `rag_documents`. Export only aggregate counts for
   review; never log hashes, content, tokens, or credentials.
2. Backfill a conversation owner only when there is an unambiguous,
   independently verified account mapping. Do not infer ownership solely
   from a client thread ID.
3. For messages with a NULL owner, copy the owner from the matched conversation
   only when the parent exists and the result is unambiguous. For a populated
   but conflicting `user_id`, quarantine the row for investigation rather
   than overwriting either side.
4. For memories, fill a missing owner from the conversation only when a
   non-NULL `thread_id` resolves to an owned conversation and any existing
   `user_id` agrees. A memory with no thread and no user, a missing parent, or
   conflicting owners is excluded from user policies until manually resolved.
5. For each RAG document, derive ownership only through its exact conversation
   thread. Orphaned or ambiguous documents are quarantined/excluded; do not
   add a heuristic based on filename, content, or uploader identity.
6. Validate organization creators against organization memberships and verify
   that at least one valid owner remains. Do not silently add every organization
   member to every project. Existing personal-organization creation is not
   proof that historic membership rows are complete.
7. Validate project membership candidates against organization membership.
   The project creator membership created by the model event is an application
   behavior, not a database constraint; do not assume it repaired historic
   projects. Repair only confirmed membership intent.
8. Check task assignees and milestones belong to the same project; check
   dependency endpoints share the recorded `project_id`. Check all nullable
   organization/project links for cross-parent mismatches.
9. Restrict GitHub sync states without an `integration_repositories` mapping
   to the integration connector and organization managers until project
   scope is recorded. Do not grant all organization members access to every
   imported repository merely because the connection is organization-scoped.
10. Check run/requester organization membership, project/organization
    consistency, artifact/run/project consistency, schedule/project
    consistency, and PR-review/sync-state consistency. Quarantine mismatches.
11. Inventory existing LangGraph thread IDs. Only IDs that can be tied to the
    verified user prefix and a user-owned conversation may be visible to a
    user policy. Unmapped legacy checkpoints remain excluded pending a
    separately reviewed migration/backfill.

No production data was modified by this task.

## Proposed RLS policy matrix

This is a least-privilege proposal, not installed policy SQL. `uid` means the
positive integer from the verified transaction identity; missing/empty
identity denies user-scoped access. All write policies must validate both the
row's scope and its parent (`USING` and `WITH CHECK`). "No runtime access"
means no policy and no table grant for that operation.

| Table | SELECT | INSERT | UPDATE | DELETE | Scope / parent verification |
|---|---|---|---|---|---|
| `users` | Self row only; pre-auth lookup via password routine | Password/Google creation routines only | No direct runtime update; narrowly scoped auth/profile routine | No runtime delete | User scope by `id = uid`; auth functions are the only bootstrap exception. |
| `conversations` | Owner | Owner must equal `uid` | Owner | Owner | User scope; row `user_id = uid`. |
| `chat_messages` | Owner and parent conversation owner | `user_id = uid` and parent thread belongs to `uid` | Same row and parent checks | Same row and parent checks | User scope; require `thread_id -> conversations.thread_id` with matching owner. |
| `long_term_memory` | Owner; if `thread_id` exists, parent owner too | `user_id = uid`; optional parent must belong to `uid` | Same row and parent checks | Same row and parent checks | User scope; nullable parent is allowed only with a non-NULL matching owner. |
| `rag_documents` | Conversation owner | Conversation owner | Conversation owner | Conversation owner | User scope inherited through exact `thread_id -> conversations`; no direct owner column/FK. |
| `organizations` | Organization members | Creator must be `uid` and creator becomes owner | Organization owner/admin | No runtime delete until cascade and last-owner behavior are explicitly designed | Organization scope; membership, not `created_by` alone, controls access. |
| `organization_members` | Members of the same organization | Organization owner/admin; new member must be the intended user | Organization owner/admin; cannot remove last owner | Organization owner/admin; preserve at least one owner | Organization scope; membership row is the authority. |
| `projects` | Project members only | Organization owner/admin; creator must join project | Project owner/admin | No runtime delete until project-data cascade is explicitly designed | Project scope. Organization membership alone does not grant project access. |
| `project_members` | Members of that project | Project owner/admin; target must already be an organization member | Project owner/admin; preserve last project owner | Project owner/admin; preserve last project owner | Project scope plus parent project's organization membership. |
| `tasks` | Project members | Project member; `created_by = uid`; assignee and milestone, if any, belong to same project | Project member; any new assignee/milestone must remain in same project | Project member; dependencies must be removed/validated first | Project scope; `project_id` parent required. |
| `task_dependencies` | Members of the shared project | Project member; both tasks and row `project_id` must match | No runtime update unless dependency mutation is explicitly exposed | Project member; same-project task endpoints | Project scope; both task parents must share the same project. |
| `milestones` | Project members | Project member | Project member | Project member only if task references are safely detached | Project scope; `project_id` parent required. |
| `meeting_notes` | Project members | Project member and `created_by = uid` | Project member; preserve creator attribution | Creator or project manager; retain audit/retention rules | Project scope; parent project required. |
| `project_documents` | Project members | Project member and `uploaded_by = uid` | Project manager or upload/processing service path | Uploader or project manager under retention rules | Project scope; parent project required. Storage object policies must match. |
| `integration_connections` | Connector and organization owner/admin; do not reveal credential references to ordinary members | Organization owner/admin and `connected_by = uid` | Connector or organization owner/admin | Organization owner/admin with child sync-state handling | Organization scope; connection's organization membership. |
| `integration_install_states` | Initiating user only while state is valid | `user_id = uid`; organization membership and optional project membership | Initiating user/service; valid state transition only | Initiating user/service | Organization plus optional project scope; if project set, it must belong to the same organization. |
| `integration_repositories` | Project members | Project manager; connection organization must equal project organization | Project manager | Project manager | Project scope and same-organization connection parent. |
| `audit_logs` | Organization owner/admin; project-specific rows additionally require project manager | Trusted backend actor `actor_id = uid` with valid org/project membership | No runtime update | No runtime delete | Organization/project scope; append-only; do not infer an audit role not present in the model. |
| `github_repository_sync_states` | Integration connector and organization owner/admin until repository-to-project mapping is mandatory | Trusted sync service for an authorized connection | Trusted sync service for that connection | Organization owner/admin/service retention path | Organization/connection scope; no project key exists on this row. |
| `github_sync_runs` | Same connection scope; if mapped to a project, require that project's membership | Trusted sync service; `triggered_by` must be `uid` or service identity | Trusted sync service | No runtime delete except retention service | Parent sync state; optional integration repository must agree with state. |
| `github_issues` | Parent sync-state policy and mapped project membership; otherwise connector/admin only | Trusted sync service | Trusted sync service | No runtime delete except sync/retention service | Inherit via sync state/connection; do not use GitHub login as owner. |
| `github_pull_requests` | Same as `github_issues` | Trusted sync service | Trusted sync service | No runtime delete except sync/retention service | Inherit via sync state/connection. |
| `github_commits` | Same as `github_issues` | Trusted sync service | Trusted sync service | No runtime delete except sync/retention service | Inherit via sync state/connection. |
| `github_pull_request_reviews` | Parent PR and sync-state scope must both authorize and identify the same sync state | Trusted sync service | Trusted sync service | No runtime delete except sync/retention service | Verify PR and review `sync_state_id` match; schema currently does not enforce it. |
| `agent_runs` | Requester; project members for project runs; org owner/admin plus requester for org-only runs | Authorized project/org member; `requested_by = uid`; project must belong to row organization | Requester for user fields; trusted worker for lifecycle/result fields | No direct user delete; retention service only | Project scope when `project_id` is set; otherwise restricted org scope. |
| `agent_approvals` | Authorized run participants | Run requester/service; requester must equal run requester | Assigned approver; if unassigned, project/org manager; preserve run scope | No direct user delete | Inherit through `agent_runs`; decision rights are not implied by organization membership. |
| `agent_events` | Authorized run participants | Trusted agent worker within run scope | No runtime update | No runtime delete | Inherit through `agent_runs`; append-only. |
| `agent_artifacts` | Authorized run participants and project members | `created_by = uid`; run and project must match and user must be project member | No runtime update absent an explicit lifecycle need | Creator or project manager | Both `agent_runs` and project parents must authorize; current schema does not enforce their consistency. |
| `agent_schedules` | Creator; project members for project schedule; org owner/admin plus creator for org-only schedule | `created_by = uid`; project must belong to organization if present | Creator or project/org manager | Creator or project/org manager | Project scope when set; otherwise limited organization scope. |
| `checkpoints` | User whose verified prefix owns thread and whose parent conversation is owned by `uid` | Same | Same | Same | User scope from server-generated `user:<uid>:conversation:<thread>` plus parent conversation. |
| `checkpoint_blobs` | Same thread and conversation checks | Same | Same | Same | Inherit checkpoint thread scope. |
| `checkpoint_writes` | Same thread and conversation checks | Same | Same | Same | Inherit checkpoint thread scope. |
| `checkpoint_migrations` | No runtime access | No runtime access | No runtime access | No runtime access | Global checkpointer migration metadata; migration/deployment role only. |
| `keep_alive_logs` | No user-runtime access; separate health/operations access if needed | Health/operations service only | No runtime update | No runtime delete | Global operational data, not user-owned. |

The runtime role must also have no access to `alembic_version` or migration
metadata unless a specifically reviewed health requirement proves it needs
read access. Organization membership never implies project membership; every
project-scoped row must be checked through `project_members`. Parent-child and
cross-parent consistency conditions above need matching foreign keys or RLS
checks in migration 006; application checks alone are not sufficient.

## PostgreSQL integration setup and results

The existing identity test module requires `PAGETRAIL_TEST_POSTGRES_URL`. That
variable is not configured in this workspace. A local PostgreSQL 17 Windows
service is running, but no authorized local administrator connection was
available without credentials. I did not inspect `.env`, use production
credentials, create a role/database, or run SQL against production.

The test fixtures now require pre-created policies and table ownership
separate from `pagetrail_test_runtime`. Create an empty, disposable local
database named `pagetrail_rls_test`, create a login test role with
`NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE`, and use a distinct
administrator/owner URL for setup. Keep both URLs local and out of source
control. Set `PAGETRAIL_TEST_POSTGRES_URL` and
`PAGETRAIL_TEST_POSTGRES_ADMIN_URL` only in the local shell, then run:

```powershell
$env:PYTHONPATH="backend"
python backend/tests/setup_postgres_rls.py
python -m pytest backend/tests/test_database_identity_postgres.py -q
```

The setup script rejects non-loopback hosts, any database name other than
`pagetrail_rls_test`, a test URL not logging in as `pagetrail_test_runtime`,
and pre-existing application/checkpoint tables. It creates only the isolated
test fixtures, runs LangGraph's one-time schema setup with the separate
administrator connection, and never drops or truncates tables. The SQL fixture
enables and forces RLS on the test `users`, `conversations`, `rag_documents`,
and checkpoint data tables, seeds two isolated owners, and grants the test
role explicit access while revoking public schema `CREATE`. PostgreSQL tests
assert role attributes, RLS/FORCE RLS,
and table ownership before exercising SELECT/INSERT/UPDATE/DELETE boundaries,
connection reuse across commit/rollback, RAG retrieval, and real LangGraph
checkpoint operations.

No PostgreSQL RLS integration result is claimed by this report. These tests
remain blocked on a dedicated test database and separately authorized local
provisioning credentials.

## Blockers before migration 006

1. Obtain and review a read-only production schema/data audit with aggregate
   owner-null, orphan, and cross-parent mismatch counts. Decide quarantine
   handling before backfill.
2. Review and implement the auth definer routines with exact role ownership,
   fixed paths, schema-qualified objects, and runtime-only `EXECUTE` grants.
   Update auth routes in the same deployment sequence so password and Google
   login remain available during RLS rollout.
3. Decide organization-only visibility, project membership semantics,
   integration connection access, agent worker privileges, and audit-log
   retention. Do not grant broad organization access to projects.
4. Resolve missing project/organization consistency constraints and GitHub
   sync/project mapping gaps. Decide how unmapped GitHub records and old
   checkpoint threads are excluded or migrated.
5. Provision a disposable PostgreSQL test database using separate owner and
   runtime-test roles; run actual RLS, RAG, and LangGraph tests and retain the
   role/catalog checks as required evidence.
6. Review every table/sequence/function grant for the final runtime role.
   Keep it non-superuser, `NOBYPASSRLS`, not an owner, without `LOGIN` until
   operations separately approves provisioning, without schema `CREATE`, and
   distinct from migration and auth-definer roles.
7. Generate and review migration SQL and an application rollout/rollback plan.
   Do not enable production RLS or run migration 006 until all previous gates
   are closed.

## Validation status

| Validation | Result |
|---|---|
| Full backend suite | `44 passed, 3 skipped`; PostgreSQL-only cases skipped because the test URL is unset. |
| PostgreSQL integration tests | Three PostgreSQL-only cases exist; not run because test/admin URLs are unavailable. |
| Focused authentication/RAG/identity tests | `16 passed, 3 skipped`; PostgreSQL-only cases skipped. |
| PostgreSQL RAG and checkpoint RLS | Fixtures and tests are prepared; not executed without the dedicated database. |
| Production RLS/migration/data | No production changes or data queries performed. |

