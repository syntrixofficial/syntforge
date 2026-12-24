"""Guests, sign-up approval, and daily limits that hold across every guest on one network address."""

from alembic import op

revision = "0003"
down_revision = "0002"

SCHEMA = """
alter table organizations
  add column status text not null default 'active' check (status in ('guest', 'pending', 'approved', 'declined', 'active')),
  -- a keyed hash of the network address, never the address itself
  add column client text;
create index on organizations (client, created_at) where client is not null;
alter table usage_events add column client text;
create index on usage_events (client, at) where client is not null;
alter table revisions add column client text;
create index on revisions (client, created_at) where client is not null;

create table signup_requests (
  id uuid primary key, org_id uuid not null references organizations on delete cascade,
  user_id uuid not null references users on delete cascade, client text,
  token_hash text not null unique, confirm_hash text unique, mailed_at timestamptz,
  created_at timestamptz not null default now(), expires_at timestamptz not null,
  decision text check (decision in ('approved', 'declined')), decided_at timestamptz);
create index on signup_requests (client, created_at);
create index on signup_requests (org_id);

-- money set aside for a Claude call that is still running, so parallel calls cannot pass a limit together
create table ai_holds (
  id uuid primary key, org_id uuid not null references organizations on delete cascade, client text,
  revision_id uuid references revisions on delete cascade, usd numeric(12, 6) not null, expires_at timestamptz not null);
"""

FUNCTIONS = """
-- These look across tenants, so they run with the owner's rights and return totals or identifiers only.
create function client_spend_since(who text, start timestamptz) returns numeric
  language sql stable security definer set search_path = public as
  $$ select coalesce(sum(cost_usd), 0) from usage_events where client = who and at >= start $$;
create function client_builds_since(who text, start timestamptz) returns bigint
  language sql stable security definer set search_path = public as
  $$ select count(*) from revisions where client = who and created_at >= start and state <> 'error' $$;

-- Removes the designs and logins of guests whose session has ended. Spending records stay for the monthly total.
create function forget_guests(at_most int) returns table (gone_org uuid, gone_revision uuid)
language plpgsql security definer set search_path = public as $$
declare orgs uuid[]; people uuid[];
begin
  select array_agg(g.id) into orgs from (
    select o.id from organizations o
     where o.status in ('guest', 'declined') and exists (select from memberships m where m.org_id = o.id)
       and not exists (select from sessions s where s.org_id = o.id and s.expires_at > now())
     order by o.created_at limit at_most for update skip locked) g;
  if orgs is null then return; end if;
  return query select r.org_id, r.id from revisions r where r.org_id = any(orgs) and r.state = 'done';
  select array_agg(m.user_id) into people from memberships m where m.org_id = any(orgs);
  delete from projects where org_id = any(orgs);
  delete from users u where u.id = any(people)
     and not exists (select from memberships m where m.user_id = u.id and m.org_id <> all(orgs));
  delete from memberships where org_id = any(orgs);
end $$;
"""
NAMES = ("client_spend_since(text, timestamptz)", "client_builds_since(text, timestamptz)", "forget_guests(int)")


def upgrade() -> None:
    op.execute(SCHEMA)
    op.execute(FUNCTIONS)
    for name in NAMES:
        op.execute(f"revoke all on function {name} from public")
        op.execute(f"grant execute on function {name} to syntforge_app")
    for table in ("signup_requests", "ai_holds"):
        op.execute(f"grant select, insert, update, delete on {table} to syntforge_app")
        op.execute(f"alter table {table} disable row level security")


def downgrade() -> None:
    for name in NAMES:
        op.execute(f"drop function {name}")
    op.execute("drop table ai_holds, signup_requests")
    op.execute("alter table revisions drop column client")
    op.execute("alter table usage_events drop column client")
    op.execute("alter table organizations drop column client, drop column status")
