from __future__ import annotations

import threading
import uuid
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from syntforge.pipeline import make_zip

from app import storage
from app.config import settings
from app.db import transaction
from app.models import AuditEntry, Project, Revision, UsageEvent
from app.worker import claim, run_one

SPEC = {"name": "Bench Logger", "mcu": "atmega328p", "sensors": ["temp-humidity", "motion"]}


def org_of(client) -> uuid.UUID:
    from app.models import SessionToken
    from app.security import digest

    with transaction() as s:
        return s.scalar(select(SessionToken.org_id).where(SessionToken.token_hash == digest(client.cookies["sf_session"])))


def project(client) -> str:
    r = client.post("/api/projects", json={"name": "Logger"})
    assert r.status_code == 201
    return r.json()["id"]


def finished(client, tmp_path, verdict: str = "pass") -> str:
    """A revision with a finished build, without spending minutes on a real one."""
    rid = client.post(f"/api/projects/{project(client)}/revisions", json={"spec": SPEC}).json()["id"]
    org = org_of(client)
    folder = tmp_path / rid
    folder.mkdir()
    (folder / "REPORT.md").write_text("# report")
    storage.save(org, uuid.UUID(rid), make_zip(folder, "bench-logger"))
    with transaction(org) as s:
        s.execute(update(Revision).where(Revision.id == uuid.UUID(rid)).values(state="done", verdict=verdict, report={"checks": []}))
    return rid


# ---- accounts and sessions -----------------------------------------------------------------------


def test_sign_in_and_out(account, new_client) -> None:
    c = account()
    email = c.get("/api/me").json()["email"]
    c.post("/api/auth/logout")
    assert c.get("/api/me").status_code == 401
    d = new_client()
    assert d.post("/api/auth/login", json={"email": email.upper(), "password": "correct horse battery"}).status_code == 200
    assert d.get("/api/me").json()["role"] == "owner"


def test_password_guessing_is_throttled(account, new_client) -> None:
    c = account()
    email = c.get("/api/me").json()["email"]
    d = new_client()
    codes = [d.post("/api/auth/login", json={"email": email, "password": "wrong"}).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    with transaction() as s:
        s.execute(text("delete from login_failures"))


def test_requests_from_other_sites_are_refused(account) -> None:
    c = account()
    assert c.post("/api/projects", json={"name": "x"}, headers={"origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/projects", json={"name": "x"}, headers={"x-requested-with": ""}).status_code == 403


def test_everything_needs_a_session(new_client) -> None:
    c = new_client()
    for path in ("/api/me", "/api/projects", "/api/usage", "/api/team", "/api/audit", f"/api/revisions/{uuid.uuid4()}"):
        assert c.get(path).status_code == 401, path


# ---- tenant isolation ----------------------------------------------------------------------------


def test_one_tenant_cannot_reach_another(account, tmp_path) -> None:
    a, b = account("A"), account("B")
    rid = finished(a, tmp_path)
    pid = a.get("/api/projects").json()[0]["id"]
    assert b.get("/api/projects").json() == []
    for method, path in (
        ("get", f"/api/projects/{pid}"), ("get", f"/api/revisions/{rid}"), ("get", f"/api/revisions/{rid}/files"),
        ("get", f"/api/revisions/{rid}/package.zip"), ("get", f"/api/revisions/{rid}/files/REPORT.md"),
    ):  # fmt: skip
        assert getattr(b, method)(path).status_code == 404, path
    assert b.post(f"/api/projects/{pid}/revisions", json={"spec": SPEC}).status_code == 404
    assert b.post(f"/api/revisions/{rid}/approve", json={"note": "mine now"}).status_code == 404


def test_the_database_itself_enforces_isolation(account) -> None:
    a, b = account("A"), account("B")
    project(a)
    with transaction() as s:  # a query that forgot to select a tenant
        assert s.scalars(select(Project)).all() == []
    with transaction(org_of(b)) as s:
        assert s.scalars(select(Project)).all() == []
    with pytest.raises(DBAPIError, match="row-level security"), transaction(org_of(b)) as s:
        s.add(Project(org_id=org_of(a), name="planted", created_by=uuid.uuid4()))


def test_audit_log_is_append_only(account) -> None:
    a = account()
    project(a)
    with pytest.raises(DBAPIError, match="permission denied"), transaction(org_of(a)) as s:
        s.execute(update(AuditEntry).values(action="nothing happened"))
    assert [e["action"] for e in a.get("/api/audit").json()] == ["project.created"]


# ---- designs -------------------------------------------------------------------------------------


def test_invalid_spec_names_the_field(account) -> None:
    c = account()
    r = c.post(f"/api/projects/{project(c)}/revisions", json={"spec": SPEC | {"connectivity": "wifi-mqtt"}})
    assert r.status_code == 422
    assert "no radio" in r.json()["fields"][0]["message"]


def test_brief_without_api_key_falls_back_openly(account) -> None:
    r = account().post("/api/interpret", json={"brief": "Battery greenhouse monitor with humidity over WiFi and GPS"}).json()
    assert r["source"] == "offline"
    assert r["unsupported"][0]["request"] == "GPS"


def test_builds_are_unlimited_by_default(account) -> None:
    c = account()
    pid = project(c)
    assert {c.post(f"/api/projects/{pid}/revisions", json={"spec": SPEC}).status_code for _ in range(12)} == {202}
    assert c.get("/api/usage").json()["builds_limit"] is None


def test_server_owner_can_close_sign_up(account, new_client, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "allow_signup", False)
    body = {"name": "B", "email": "late@example.com", "password": "correct horse battery", "organization": "B"}
    assert new_client().post("/api/auth/signup", json=body).status_code == 403


def test_claude_spending_limit_is_a_hard_stop(account, monkeypatch) -> None:
    c = account()
    org = org_of(c)
    with transaction(org) as s:
        s.add(UsageEvent(org_id=org, kind="ai.review", effort="high", cost_usd=10))
    monkeypatch.setattr(settings(), "anthropic_api_key", SecretStr("never-called"))
    assert c.post("/api/interpret", json={"brief": "A humidity sensor with Wi-Fi"}).status_code == 429
    spec = {"spec": SPEC, "feature_request": "a hook"}
    pid = project(c)
    assert c.post(f"/api/projects/{pid}/revisions", json=spec).status_code == 429
    assert c.post(f"/api/projects/{pid}/revisions", json={"spec": SPEC}).status_code == 202  # the rest keeps working


def test_optional_build_limit_holds_under_parallel_requests(account, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "monthly_builds", 5)
    c = account()
    pid = project(c)
    codes: list[int] = []
    threads = [
        threading.Thread(target=lambda: codes.append(c.post(f"/api/projects/{pid}/revisions", json={"spec": SPEC}).status_code))
        for _ in range(9)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [202] * 5 + [429] * 4
    assert sorted(r["number"] for r in c.get(f"/api/projects/{pid}").json()["revisions"]) == [1, 2, 3, 4, 5]


def test_release_needs_a_clean_build(account, tmp_path) -> None:
    c = account()
    rid = finished(c, tmp_path)
    assert "draft" in c.get(f"/api/revisions/{rid}/package.zip").headers["content-disposition"]
    assert c.post(f"/api/revisions/{rid}/approve", json={"note": "Checked on bench"}).status_code == 200
    assert "released" in c.get(f"/api/revisions/{rid}/package.zip").headers["content-disposition"]
    assert c.get(f"/api/revisions/{rid}").json()["approved_by"] == "Ada"

    bad = finished(c, tmp_path, verdict="fail")
    assert c.post(f"/api/revisions/{bad}/approve", json={"note": "Ship it"}).status_code == 409
    with pytest.raises(IntegrityError), transaction(org_of(c)) as s:  # and not by going around the API
        s.execute(update(Revision).where(Revision.id == uuid.UUID(bad)).values(approved_at=text("now()")))


def test_file_lookup_cannot_escape_the_package(account, tmp_path) -> None:
    c = account()
    rid = finished(c, tmp_path)
    assert c.get(f"/api/revisions/{rid}/files/REPORT.md").text == "# report"
    for path in ("..%2f..%2fetc%2fpasswd", "%2fetc%2fpasswd", "../REPORT.md%00"):
        assert c.get(f"/api/revisions/{rid}/files/{path}").status_code == 404


# ---- team ----------------------------------------------------------------------------------------


def test_invitations_and_roles(account, new_client) -> None:
    owner = account()
    link = owner.post("/api/team/invitations", json={"email": "v@example.com", "role": "viewer"}).json()["link"]
    viewer = new_client()
    body = {"token": link.split("#")[1], "name": "Vi", "password": "another long password"}
    assert viewer.post("/api/auth/join", json=body).status_code == 201
    assert new_client().post("/api/auth/join", json=body).status_code == 404  # single use
    assert viewer.get("/api/projects").status_code == 200
    assert viewer.post("/api/projects", json={"name": "no"}).status_code == 403
    assert viewer.get("/api/audit").status_code == 403
    members = {m["name"]: m["id"] for m in owner.get("/api/team").json()["members"]}
    assert owner.delete(f"/api/team/members/{members['Ada']}").status_code == 409  # last owner
    assert owner.delete(f"/api/team/members/{members['Vi']}").status_code == 200
    assert viewer.get("/api/projects").status_code == 401  # access ends at once


# ---- worker --------------------------------------------------------------------------------------


def _drain() -> None:
    while claim():
        pass
    with transaction() as s:
        assert claim() is None
        del s


def test_queue_hands_each_job_to_one_worker(account) -> None:
    _drain()
    c = account()
    pid = project(c)
    wanted = {c.post(f"/api/projects/{pid}/revisions", json={"spec": SPEC}).json()["id"] for _ in range(4)}
    got: list[str] = []
    threads = [threading.Thread(target=lambda: got.extend(str(j[0]) for j in [claim()] if j)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(got) == sorted(wanted)


@pytest.mark.toolchain
def test_a_real_build_through_the_worker(account) -> None:
    _drain()
    c = account()
    rid = c.post(f"/api/projects/{project(c)}/revisions", json={"spec": SPEC}).json()["id"]
    job = claim()
    assert job
    run_one(*job)
    r = c.get(f"/api/revisions/{rid}").json()
    assert (r["state"], r["verdict"]) == ("done", "pass"), r["error"]
    assert set(r["stages"].values()) == {"done"}
    names = {f["path"] for f in c.get(f"/api/revisions/{rid}/files").json()}
    assert {"enclosure/base.stl", "hardware/bench-logger.kicad_sch", "firmware/build/firmware.hex"} <= names
    assert c.get(f"/api/revisions/{rid}/files/hardware/bench-logger.glb").content[:4] == b"glTF"


def test_claude_limit_for_the_whole_server(account, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "monthly_ai_usd_server", 0.5)
    monkeypatch.setattr(settings(), "anthropic_api_key", SecretStr("test"))
    first, second = account("One"), account("Two")
    org = org_of(first)
    with transaction(org) as s:
        s.add(UsageEvent(org_id=org, kind="ai.interpret", cost_usd=1))
    for c in (first, second):  # the other team spent nothing, but the server's owner pays one bill
        r = c.post("/api/interpret", json={"brief": "A battery powered humidity logger"})
        assert r.status_code == 429 and "server" in r.json()["detail"]


class FakeSandbox:
    def __init__(self) -> None:
        self.created: list[dict] = []
        self.commands: list[tuple] = []
        self.destroyed: list[str] = []
        self.error: Exception | None = None

    def install(self, monkeypatch) -> None:
        from vercel.sandbox import sync

        def create(**kw):
            if self.error:
                raise self.error
            self.created.append(kw)
            return SimpleNamespace(create_command=lambda *a, **k: self.commands.append((a, k)))

        monkeypatch.setattr(settings(), "sandbox_image", "worker")
        monkeypatch.setattr(sync, "create_sandbox", create)
        monkeypatch.setattr(sync, "get_sandbox", lambda name: SimpleNamespace(destroy=lambda: self.destroyed.append(name)))


@pytest.fixture
def machines(monkeypatch) -> FakeSandbox:
    pytest.importorskip("vercel.sandbox")
    fake = FakeSandbox()
    fake.install(monkeypatch)
    return fake


def _request(client) -> tuple[str, uuid.UUID]:
    return client.post(f"/api/projects/{project(client)}/revisions", json={"spec": SPEC}).json()["id"], org_of(client)


def _revise(revision_id: str, org: uuid.UUID, sql: str) -> None:
    with transaction(org) as s:
        s.execute(text(f"update revisions set {sql} where id = :id"), {"id": revision_id})


def test_each_build_gets_its_own_machine(account, machines, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "anthropic_api_key", SecretStr("sk-secret"))
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", "0123456789abcdef0123")
    c = account()
    r, org = _request(c)
    assert machines.created[0]["image"] == "worker:0123456789ab"  # the worker from the same commit as the app
    assert machines.created[0]["name"] == f"build-{uuid.UUID(r).hex}-0" and machines.created[0]["persistent"] is False
    env = machines.commands[0][1]["env"]
    assert "SF_ANTHROPIC_API_KEY" not in env and "VERCEL_OIDC_TOKEN" not in env  # only what this build needs
    c.get(f"/api/revisions/{r}")
    assert len(machines.created) == 1 and not machines.destroyed  # watching a healthy build changes nothing
    _revise(r, org, "state = 'done', verdict = 'pass', finished_at = now()")
    c.get(f"/api/revisions/{r}")
    assert machines.destroyed[0] == machines.created[0]["name"]


def test_a_lost_machine_is_replaced_and_then_given_up(account, machines) -> None:
    c = account()
    r, org = _request(c)
    _revise(r, org, "created_at = now() - interval '6 minutes'")
    c.get(f"/api/revisions/{r}")
    assert machines.created[-1]["name"].endswith("-1")
    _revise(r, org, "created_at = now() - interval '30 minutes'")
    c.get(f"/api/revisions/{r}")
    assert len(machines.created) == 2
    assert c.get(f"/api/revisions/{r}").json()["state"] == "error"


def test_a_used_up_allowance_is_explained(account, machines) -> None:
    import httpx2
    from vercel.sandbox import SandboxApiError

    machines.error = SandboxApiError(httpx2.Response(402), "Payment required")
    c = account()
    found = c.get(f"/api/revisions/{_request(c)[0]}").json()
    assert found["state"] == "error" and "build time for the month" in found["error"]
