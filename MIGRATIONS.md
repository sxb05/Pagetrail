# Pagetrail database migrations

## Safety boundaries

- Migrations are version-controlled Alembic operations.
- FastAPI startup does not execute migrations or call schema mutation helpers.
- Legacy `init_db()`, `init_rag_db()` and `init_database.main()` remain callable
  as backward-compatible explicit local-development wrappers. They require
  `PAGETRAIL_ALLOW_LEGACY_INIT=true` and `ALEMBIC_DATABASE_URL`, refuse remote
  hosts, and invoke Alembic instead of calling `create_all()`.
- Do not stamp or upgrade production until a read-only schema comparison is
  complete and the baseline matches.
- Never commit database URLs or credentials.
- The migration role must be separate from the runtime role where possible.

## Legacy initialization behavior

`app.db.session.init_db()` is an explicit local-development compatibility
wrapper. It requires `PAGETRAIL_ALLOW_LEGACY_INIT=true` and
`ALEMBIC_DATABASE_URL`, refuses remote hosts, and invokes Alembic. It does not
fall back to `DATABASE_URL` or `DATABASE_ADMIN_URL`.
`app.services.rag.init_rag_db()` delegates to the same Alembic wrapper.
`app.scripts.init_database.main()` delegates to the same wrapper and is
deprecated.

FastAPI lifespan does not call any of these functions. Render deployments
must not run legacy initialization or migrations automatically.

## Initial revisions

- `001_existing_production` describes the read-only-inspected production-era
  schema: users, conversations, chat messages, long-term memory, RAG documents,
  LangGraph checkpoint tables, keep-alive logs, pgvector, and the RLS state on
  existing application tables.
- `002_project_operations` creates only the newly introduced project,
  organization, agent, integration, and audit tables.

The baseline has not been stamped against production. The production schema
was read-only inspected and contains no project operations tables. It also
contains no RLS policies, while RLS is enabled on several existing tables.
The migration account observed was PostgreSQL with `BYPASSRLS=true`; this does
not prove RLS protection for the application role.

RLS for the new tables is intentionally not enabled by 002 until ownership
relationships and backend roles/policies are explicitly designed and reviewed.
Application membership checks remain required. Do not assume RLS is secure
without policy inspection.

## Read-only database comparison

| Database object | Production currently | Expected after migrations | Action |
|---|---|---|---|
| `users`, `conversations`, `chat_messages`, `long_term_memory` | Present with baseline columns and indexes | Same | Document in 001; no destructive changes |
| `rag_documents` (`vector(3072)`) | Present; pgvector 0.8.2 | Same | Document in 001; verify existing dimension |
| LangGraph `checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations` | Present | Same | Document baseline; library owns future checkpoint migrations |
| `keep_alive_logs` | Present | Same | Document in 001 |
| `projects`, `project_members`, `tasks`, `milestones`, `task_dependencies`, `project_documents`, `meeting_notes` | Missing | Created by 002 | Create only missing tables |
| `organizations`, `organization_members` | Missing | Created by 002 | Create before projects |
| `agent_runs`, `agent_approvals`, `agent_events`, `agent_artifacts`, `agent_schedules` | Missing | Created by 002 | Create with relationships |
| `integration_connections`, `audit_logs` | Missing | Created by 002 | Create with indexes and constraints |
| Existing RLS enabled tables | RLS enabled; no policies found | Preserve existing state | Do not invent policies |
| New-table RLS | N/A | Still no policy migration | Gap remains; application authorization required |
| Current role | `postgres`, `BYPASSRLS=true` | Migration role TBD | RLS protection of backend role is unverified |

## Development setup

Set only the migration target:

```powershell
$env:PYTHONPATH="backend"
$env:ALEMBIC_DATABASE_URL="postgresql+psycopg://<development-user>:<password>@<development-host>:5432/postgres"
```

The URL must use SSL. The Alembic environment refuses to run without
`ALEMBIC_DATABASE_URL`; it does not fall back to runtime database settings.

Install and inspect:

```powershell
python -m pip install -r backend/requirements.txt
python -m alembic -c backend/alembic.ini current
python -m alembic -c backend/alembic.ini heads
python -m alembic -c backend/alembic.ini history
```

Review SQL before applying:

```powershell
python -m alembic -c backend/alembic.ini upgrade head --sql
python -m alembic -c backend/alembic.ini upgrade head --sql > migration.sql
```

Apply to development only:

```powershell
python -m alembic -c backend/alembic.ini upgrade head
python -m pytest backend/tests -v
```

After the development migration succeeds, inspect the target:

```powershell
python -m alembic -c backend/alembic.ini current
python -m alembic -c backend/alembic.ini check
```

## Production procedure

1. Export a verified backup or Supabase point-in-time backup.
2. Run the read-only target preflight in the GitHub migration workflow or
   locally against a reviewed production connection.
3. Confirm every baseline table, column, constraint, and index matches.
4. Confirm no project-operation tables exist, or stop if migration 003 has
   already been applied.
5. Set `ALEMBIC_DATABASE_URL` to the reviewed production migration URL.
6. Confirm the printed host and database on a terminal session.
7. Run the migration only from the manual, environment-approved GitHub
   workflow. The workflow never stamps revisions and never runs on application
   startup or normal GitHub auto-deploy.

For an operator review, use:

```powershell
$env:PYTHONPATH="backend"
$env:ALEMBIC_DATABASE_URL="postgresql+psycopg://<migration-user>:<password>@<host>:5432/<database>"
python backend/scripts/verify_migration_target.py
python -m alembic -c backend/alembic.ini upgrade 003_personal_organizations
python -m alembic -c backend/alembic.ini current
python -m alembic -c backend/alembic.ini check
```

This path applies 001 as a no-op baseline against an existing production
schema, then applies 002 and 003. It never uses `stamp head`, `stamp 001`, or
`Base.metadata.create_all()` as migration replacements.

## Failed migration

Alembic records a revision only after the transaction completes. Before
retrying, inspect `alembic_version` and application logs, restore only under
the organization's incident procedure if rollback is required, and resolve the
failed SQL manually. Do not reset or drop tables. Do not edit an already
applied migration; add a new forward-only repair revision.

## Database identity and RLS prerequisites (Task 02B)

The custom HS256 JWT currently uses `sub` for the username and `exp` for the
expiry (30 minutes by default). There is no refresh-token endpoint; clients
sign in again to obtain a new access token. New tokens retain those claims and
add `uid`, the stable `users.id`.
The backend verifies the signature and expiry, requires a positive integer
`uid`, then uses it to set transaction-local `app.user_id` with a bound
parameter. It never takes that setting from a request field. Tokens issued
before this change have no `uid` and are rejected; users must sign in again
after deployment. No production role, URL, or environment variable was
changed by Task 02B.

SQLAlchemy sessions apply the setting at each PostgreSQL transaction start.
The RAG engine applies it inside each transaction, and the LangGraph
checkpointer pool applies it on each connection checkout inside the same
transaction as the checkpoint query. Empty identity is applied to anonymous
transactions; PostgreSQL `SET LOCAL` semantics ensure it cannot survive the
transaction or leak through a pooled connection. Policies should safely handle
an empty/missing setting, for example with `NULLIF(current_setting('app.user_id',
true), '')::integer`.

Signup, password login, and Google login have no verified Pagetrail JWT yet.
They run with an empty database identity. Before enabling RLS on `users`,
revision 006 must provide a separate, narrowly scoped authentication path
(such as fixed-search-path `SECURITY DEFINER` functions with `PUBLIC` execution
revoked and execution granted only to the runtime role, or a separately
credentialed auth role). It must support username/password lookup for the
existing application-side password verifier, user creation, and Google
account lookup/link/create without exposing a generic unauthenticated user
table read or write policy. Authenticated `/me` lookups use `uid` and the
transaction-local identity. Runtime application code no longer invokes
`PostgresSaver.setup()`; checkpoint table and policy changes must be
migration-owned.

### Ownership sources for revision 006

Policies must follow the actual columns and foreign keys in
`backend/app/db/models.py` and Alembic revisions 001-005; these are ownership
paths to design policies around, not policies themselves:

| Tables | Existing ownership/relationship path |
|---|---|
| `users` | `users.id` is the JWT `uid`; self-row access only after authentication. Registration and credential lookup need the separate auth path described above. |
| `conversations` | `user_id -> users.id`. |
| `chat_messages` | `user_id -> users.id` and `thread_id -> conversations.thread_id`; enforce that the message owner and parent conversation both match the identity. |
| `long_term_memory` | `user_id -> users.id`; optional `thread_id -> conversations.thread_id`; enforce the parent conversation ownership when a thread is present. |
| `rag_documents` | Has `thread_id` but no declared FK or `user_id`; resolve ownership through `conversations.thread_id -> conversations.user_id`. |
| `organizations`, `organization_members` | `organizations.created_by -> users.id`; membership rows connect `organization_id` to `user_id`. Organization access should use membership, including owner/admin role checks for writes. |
| `projects`, `project_members` | `projects.organization_id -> organizations.id`, `projects.created_by -> users.id`; project membership connects `project_id` to `user_id`. |
| `tasks`, `milestones`, `task_dependencies` | Tasks and milestones belong to `project_id`; task `created_by` and optional `assignee_id` reference users, with an assignee/project membership FK. Dependencies reference both tasks and their shared `project_id`. |
| `meeting_notes`, `project_documents` | Each belongs to `project_id`; respectively `created_by` and `uploaded_by` reference users. |
| `integration_connections`, `integration_install_states`, `integration_repositories`, `audit_logs` | Connections and install state belong to an organization, with connector/user references; repositories link a connection and project; audit rows link organization, optional project, and actor. |
| GitHub sync tables (`github_repository_sync_states`, `github_sync_runs`, `github_issues`, `github_pull_requests`, `github_commits`, `github_pull_request_reviews`) | Sync state belongs to an integration connection; runs and imported records belong to the sync state, runs optionally link an integration repository and triggering user, and reviews also link a pull request. Resolve through the organization/project membership path, not GitHub account identifiers. |
| `agent_runs`, `agent_approvals`, `agent_events`, `agent_artifacts`, `agent_schedules` | Runs link organization, optional project, and requester; approvals/events/artifacts link to a run (and artifacts also link project and creator); schedules link organization, optional project, and creator. |
| LangGraph `checkpoints`, `checkpoint_blobs`, `checkpoint_writes` | These tables have no user FK. Their shared `thread_id` is server-generated as `user:<uid>:conversation:<conversation-thread-id>`; policies must scope the thread to the transaction identity. `checkpoint_migrations` is global migration metadata and must not be set up or modified by the runtime role. |

`conversations.user_id`, `chat_messages.user_id`, `long_term_memory.user_id`,
and `long_term_memory.thread_id` are nullable; legacy null-owned rows need an
explicit migration/backfill or exclusion decision before enforcing owner
policies. `rag_documents` ownership is indirect and has no FK to enforce.
Revision 006 must also define organization/project membership semantics for
reads and writes (including cross-organization consistency); do not infer
missing foreign keys or ownership columns.

The production `pagetrail_runtime` role currently has no `LOGIN` privilege.
That and the runtime database URL remain deployment blockers: after 006 is
reviewed and applied through the migration process, operations must separately
provision the approved least-privilege runtime connection. Keep that role
`NOBYPASSRLS`, non-superuser, without schema `CREATE`, and limited to explicit
application-table grants. Do not use the migration/admin role for normal
application traffic.

Task 02B.1's auth-bootstrap decision, threat boundary, ownership/backfill
assessment, proposed CRUD policy matrix, and migration blockers are recorded
in [RLS_READINESS.md](./RLS_READINESS.md). No policy SQL or migration 006 is
installed by that report.
