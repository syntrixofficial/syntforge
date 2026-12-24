"""Initial schema with row-level security."""

from alembic import op

revision = "0001"
down_revision = None

TABLES = """
create table organizations (
  id uuid primary key, name text not null check (length(name) between 1 and 120),
  created_at timestamptz not null default now());
create table users (
  id uuid primary key, email text not null unique check (email = lower(email)), name text not null, password_hash text not null,
  created_at timestamptz not null default now());
create table memberships (
  org_id uuid not null references organizations on delete cascade, user_id uuid not null references users on delete cascade,
  role text not null check (role in ('owner', 'engineer', 'viewer')), created_at timestamptz not null default now(),
  primary key (org_id, user_id));
create table sessions (
  token_hash text primary key, user_id uuid not null references users on delete cascade,
  org_id uuid not null references organizations on delete cascade, expires_at timestamptz not null);
create index on sessions (user_id);
create table login_failures (
  id bigint generated always as identity primary key, email text not null, ip text not null, at timestamptz not null default now());
create index on login_failures (at);
create table invitations (
  id uuid primary key, org_id uuid not null references organizations on delete cascade, email text not null,
  role text not null check (role in ('owner', 'engineer', 'viewer')), token_hash text not null unique,
  expires_at timestamptz not null, accepted_at timestamptz);

create table projects (
  id uuid primary key, org_id uuid not null references organizations on delete cascade,
  name text not null check (length(name) between 1 and 120), brief text not null default '',
  created_by uuid not null references users, created_at timestamptz not null default now());
create index on projects (org_id, created_at desc);
create table revisions (
  id uuid primary key, org_id uuid not null references organizations on delete cascade,
  project_id uuid not null references projects on delete cascade, number int not null, spec jsonb not null,
  feature_request text not null default '',
  state text not null default 'queued' check (state in ('queued', 'running', 'done', 'error')),
  stages jsonb not null default '{}', verdict text check (verdict in ('pass', 'warn', 'fail')), report jsonb, review jsonb, error text,
  created_by uuid not null references users, created_at timestamptz not null default now(), finished_at timestamptz,
  approved_by uuid references users, approved_at timestamptz, approval_note text,
  attempts int not null default 0, heartbeat_at timestamptz,
  unique (project_id, number),
  -- a revision that failed a check can never carry an approval, whatever the application does
  constraint approval_needs_a_sound_build check (approved_at is null or (state = 'done' and verdict in ('pass', 'warn'))));
create index revisions_queue on revisions (created_at) where state in ('queued', 'running');
create table usage_events (
  id uuid primary key, org_id uuid not null references organizations on delete cascade, revision_id uuid references revisions on delete set null,
  kind text not null, effort text, input_tokens int not null default 0, output_tokens int not null default 0,
  cost_usd numeric(12, 6) not null default 0, at timestamptz not null default now());
create index on usage_events (org_id, at);
create table audit_log (
  id uuid primary key, org_id uuid not null references organizations on delete cascade, user_id uuid, action text not null,
  target text not null default '', detail jsonb not null default '{}', at timestamptz not null default now());
create index on audit_log (org_id, at desc);
"""

TENANT_TABLES = ("projects", "revisions", "usage_events", "audit_log")

QUEUE = """
-- The worker serves every tenant, so claiming a job is the one operation that looks across them.
-- It runs with the owner's rights, returns identifiers only, and is safe under concurrency.
create function claim_revision(stale interval, max_attempts int) returns table (revision_id uuid, revision_org uuid)
language plpgsql security definer set search_path = public as $$
begin
  update revisions set state = 'error', error = 'The build stopped responding and was given up.', finished_at = now()
   where state = 'running' and heartbeat_at < now() - stale and attempts >= max_attempts;
  return query
  update revisions r set state = 'running', attempts = r.attempts + 1, heartbeat_at = now(), stages = '{}'
   where r.id = (select q.id from revisions q
                  where q.state = 'queued' or (q.state = 'running' and q.heartbeat_at < now() - stale)
                  order by q.created_at for update skip locked limit 1)
  returning r.id, r.org_id;
end $$;
"""


def upgrade() -> None:
    op.execute(TABLES)
    op.execute(QUEUE)
    op.execute(
        """do $$ begin
             if not exists (select from pg_roles where rolname = 'syntforge_app') then
               create role syntforge_app login nosuperuser nobypassrls;
             end if;
           end $$"""
    )
    op.execute("grant usage on schema public to syntforge_app")
    op.execute("grant select, insert, update, delete on all tables in schema public to syntforge_app")
    op.execute("grant usage on all sequences in schema public to syntforge_app")
    op.execute("revoke update, delete on audit_log, usage_events from syntforge_app")  # history is append only
    op.execute("revoke all on function claim_revision(interval, int) from public")
    op.execute("grant execute on function claim_revision(interval, int) to syntforge_app")
    for table in TENANT_TABLES:
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy tenant on {table} using (org_id = nullif(current_setting('app.org_id', true), '')::uuid) "
            f"with check (org_id = nullif(current_setting('app.org_id', true), '')::uuid)"
        )


def downgrade() -> None:
    op.execute("drop function claim_revision(interval, int)")
    op.execute(
        "drop table audit_log, usage_events, revisions, projects, invitations, login_failures, sessions, memberships, users, organizations"
    )
