"""Applies migrations as the database owner, then sets the application role's password."""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text


def main() -> None:
    url, password = os.environ["SF_MIGRATION_URL"], os.environ["SF_APP_DB_PASSWORD"]
    if len(password) < 16:
        raise SystemExit("SF_APP_DB_PASSWORD must have at least 16 characters.")
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    with create_engine(url, isolation_level="AUTOCOMMIT").connect() as c:
        quoted = c.scalar(text("select quote_literal(cast(:p as text))"), {"p": password})
        c.execute(text(f"alter role syntforge_app password {quoted.replace(':', chr(92) + ':')}"))
    print("Database is up to date.")


if __name__ == "__main__":
    main()
