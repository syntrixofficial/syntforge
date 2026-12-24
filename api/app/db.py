"""Database access. Tenant isolation is enforced by PostgreSQL, not by remembering a WHERE clause.

The application connects as a role without BYPASSRLS. Tenant tables carry a row-level security
policy on ``app.org_id``, which is set for one transaction at a time. Forgetting to set it yields
no rows rather than everyone's.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from .config import settings


@lru_cache(maxsize=1)
def engine() -> Engine:
    return create_engine(settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=15,
                         connect_args={"prepare_threshold": None})  # fmt: skip  # poolers such as PgBouncer cannot keep prepared statements


@contextmanager
def transaction(org_id: uuid.UUID | None = None) -> Iterator[Session]:
    with Session(engine(), expire_on_commit=False) as s, s.begin():
        if org_id:
            use_org(s, org_id)
        yield s


def use_org(s: Session, org_id: uuid.UUID) -> None:
    s.execute(text("select set_config('app.org_id', :org, true)"), {"org": str(org_id)})
