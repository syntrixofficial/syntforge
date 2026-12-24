"""Server-wide Claude spending, and no access for the public roles that hosted PostgreSQL services add."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute(
        """create function ai_spend_since(start timestamptz) returns numeric
           language sql stable security definer set search_path = public as
           $$ select coalesce(sum(cost_usd), 0) from usage_events where at >= start $$"""
    )
    op.execute("revoke all on function ai_spend_since(timestamptz) from public")
    op.execute("grant execute on function ai_spend_since(timestamptz) to syntforge_app")
    # Supabase publishes the public schema over HTTP to these roles. Only the application may read it.
    op.execute(
        """do $$ declare r text; begin
             foreach r in array array['anon', 'authenticated', 'service_role'] loop
               if exists (select from pg_roles where rolname = r) then
                 execute format('revoke all on all tables in schema public from %I', r);
                 execute format('revoke all on all sequences in schema public from %I', r);
                 execute format('revoke all on all functions in schema public from %I', r);
                 execute format('revoke all on schema public from %I', r);
                 execute format('alter default privileges in schema public revoke all on tables from %I', r);
                 execute format('alter default privileges in schema public revoke all on sequences from %I', r);
                 execute format('alter default privileges in schema public revoke all on functions from %I', r);
               end if;
             end loop;
           end $$"""
    )
    # Hosted services also turn on row-level security for new tables. These hold no tenant data column to filter on.
    for table in ("organizations", "users", "memberships", "sessions", "login_failures", "invitations"):
        op.execute(f"alter table {table} disable row level security")


def downgrade() -> None:
    op.execute("drop function ai_spend_since(timestamptz)")
