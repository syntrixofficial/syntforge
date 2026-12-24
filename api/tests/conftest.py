from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

OWNER = os.environ.get("SF_TEST_OWNER_URL", "postgresql+psycopg://sf_owner:owner@localhost/postgres")
NAME = "syntforge_test"
API = Path(__file__).resolve().parents[1]


def _url(user: str) -> str:
    base = OWNER.rsplit("/", 1)[0].split("@", 1)[1]
    return f"postgresql+psycopg://{user}@{base}/{NAME}"


os.environ |= {
    "SF_DATABASE_URL": _url("syntforge_app:app"), "SF_COOKIE_SECURE": "false", "SF_PUBLIC_ORIGIN": "http://testserver",
    "SF_STORAGE_DIR": tempfile.mkdtemp(prefix="sf-store-"), 
    "SF_ANTHROPIC_API_KEY": "",
}  # fmt: skip


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    admin = create_engine(OWNER, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"drop database if exists {NAME} with (force)"))
        c.execute(text(f"create database {NAME}"))
    owner = _url(OWNER.split("//")[1].split("@")[0])
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=API, env=os.environ | {"SF_MIGRATION_URL": owner}, check=True)
    with admin.connect() as c:
        c.execute(text("alter role syntforge_app password 'app'"))
    yield


@pytest.fixture
def new_client() -> Callable:
    from fastapi.testclient import TestClient

    from app.main import app

    return lambda: TestClient(app, headers={"x-requested-with": "syntforge", "origin": "http://testserver"})


_n = 0


@pytest.fixture
def account(new_client: Callable) -> Callable:
    def make(org: str = "Acme"):
        global _n
        _n += 1
        c = new_client()
        r = c.post(
            "/api/auth/signup",
            json={"name": "Ada", "email": f"ada{_n}@example.com", "password": "correct horse battery", "organization": org},
        )
        assert r.status_code == 201, r.text
        return c

    return make
