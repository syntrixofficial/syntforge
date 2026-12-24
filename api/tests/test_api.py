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
    body = {"token": link.split("token=")[1], "name": "Vi", "password": "another long password"}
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
        assert r.status_code == 429 and "all users" in r.json()["detail"]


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


# ---- guests and approval -------------------------------------------------------------------------


@pytest.fixture
def public(monkeypatch) -> list[dict]:
    """The hosted setup: guests, approval by email, and daily limits. Returns the emails that were sent."""
    from app import mail

    for name, value in {"allow_guests": True, "require_approval": True, "daily_ai_usd": 25, "monthly_ai_usd": 0}.items():
        monkeypatch.setattr(settings(), name, value)
    monkeypatch.setattr(settings(), "anthropic_api_key", SecretStr("never-called"))
    sent: list[dict] = []
    monkeypatch.setattr(mail, "send", lambda kind, **f: sent.append({"kind": kind, **f}))
    with transaction() as s:  # each test starts a new day
        for table in ("signup_requests", "ai_holds"):
            s.execute(text(f"delete from {table}"))
    return sent


_net = iter(range(1, 250))


@pytest.fixture
def at_address():
    from fastapi.testclient import TestClient

    from app.main import app

    def make(ip: str | None = None):
        ip = ip or f"198.51.100.{next(_net)}"
        return TestClient(app, headers={"x-requested-with": "syntforge", "origin": "http://testserver"}, client=(ip, 5000))

    return make


def spend(client, usd: float) -> None:
    """Records what a real Claude call would have, in the same way."""
    from syntforge.ai.policy import MODEL, Effort, Task, Usage

    from app.worker import record_ai

    org = org_of(client)
    with transaction() as s:
        key = s.scalar(text("select case when status = 'active' then null else client end from organizations where id = :o"), {"o": org})
    record_ai(org, None, Usage(MODEL, Task.REVIEW, Effort.HIGH, round(usd * 250_000), 0), key)


class FakeClaude:
    def interpret(self, brief: str):
        from syntforge.ai.offline import interpret_offline

        return interpret_offline(brief)


@pytest.fixture
def fake_claude(monkeypatch) -> None:
    from app import routes

    monkeypatch.setattr(routes, "claude", lambda *a, **k: FakeClaude())


BRIEF = {"brief": "A battery powered humidity logger"}


def sign_up(client, email: str, name: str = "Bo"):
    return client.post(
        "/api/auth/signup", json={"name": name, "email": email, "password": "correct horse battery", "organization": "Bo Ltd"}
    )


def token_in(mail: dict) -> str:
    return mail["link"].split("token=")[1]


def test_guests_work_without_an_account(public, at_address, fake_claude, tmp_path) -> None:
    c = at_address()
    before = c.get("/api/session").json()
    assert before["me"] is None and before["site"]["guests"] is True
    assert c.post("/api/interpret", json=BRIEF).status_code == 401  # looking at the page creates nothing
    assert c.post("/api/auth/guest").status_code == 201
    me = c.get("/api/session").json()["me"]
    assert (me["status"], me["email"]) == ("guest", "")
    assert c.post("/api/interpret", json=BRIEF).status_code == 200
    rid = finished(c, tmp_path)
    assert c.get(f"/api/revisions/{rid}/package.zip").status_code == 200
    assert c.post(f"/api/revisions/{rid}/approve", json={"note": "fine by me"}).status_code == 403
    assert c.post("/api/team/invitations", json={"email": "x@example.com", "role": "owner"}).status_code == 403


def test_guests_are_off_unless_the_server_allows_them(at_address) -> None:
    assert at_address().post("/api/auth/guest").status_code == 403


def test_guest_claude_limit_counts_per_address(public, at_address, fake_claude) -> None:
    first, same_network, elsewhere = at_address("203.0.113.7"), at_address("203.0.113.7"), at_address()
    for c in (first, same_network, elsewhere):
        c.post("/api/auth/guest")
    spend(first, 10)
    for c in (first, same_network):  # a cleared cookie does not bring a new allowance
        r = c.post("/api/interpret", json=BRIEF)
        assert r.status_code == 429 and "guests" in r.json()["detail"]
        assert c.get("/api/usage").json()["ai_cost_usd"] == 10
    assert elsewhere.post("/api/interpret", json=BRIEF).status_code == 200
    again = at_address("203.0.113.7")
    assert sign_up(again, "waiting@example.com").status_code == 201
    assert again.post("/api/interpret", json=BRIEF).status_code == 429  # nor does an unapproved account


def test_yesterdays_spending_does_not_count(public, at_address, fake_claude) -> None:
    c = at_address()
    c.post("/api/auth/guest")
    org = org_of(c)
    with transaction(org) as s:
        s.execute(text("insert into usage_events (id, org_id, kind, cost_usd, client, at) select gen_random_uuid(), id, 'ai.review', 50, client, "
                       "date_trunc('day', now() at time zone 'utc') at time zone 'utc' - interval '1 second' from organizations where id = :o"), {"o": org})  # fmt: skip
    assert c.post("/api/interpret", json=BRIEF).status_code == 200


def test_ipv6_neighbours_share_one_allowance() -> None:
    from app.security import client_key

    key = lambda ip: client_key(SimpleNamespace(client=SimpleNamespace(host=ip)))  # noqa: E731
    assert key("2001:db8:1:2::1") == key("2001:db8:1:2:ffff::9") != key("2001:db8:1:3::1")
    assert key("::ffff:203.0.113.5") == key("203.0.113.5") != key("203.0.113.6")
    assert "203.0.113.5" not in key("203.0.113.5")


def test_parallel_claude_calls_cannot_pass_the_limit_together(public, at_address, monkeypatch) -> None:
    from app import routes

    gate, running = threading.Event(), []

    class Slow(FakeClaude):
        def interpret(self, brief: str):
            running.append(1)
            gate.wait(10)
            return super().interpret(brief)

    monkeypatch.setattr(routes, "claude", lambda *a, **k: Slow())
    c = at_address()
    c.post("/api/auth/guest")
    spend(c, 9.5)  # 0.50 left, and each running call sets 0.15 aside
    codes: list[int] = []
    threads = [threading.Thread(target=lambda: codes.append(c.post("/api/interpret", json=BRIEF).status_code)) for _ in range(8)]
    for t in threads:
        t.start()
    for _ in range(100):
        if len(codes) == 5:
            break
        gate.wait(0.1)
    gate.set()
    for t in threads:
        t.join()
    assert sorted(codes) == [200] * 3 + [429] * 5 and len(running) == 3
    assert c.post("/api/interpret", json=BRIEF).status_code == 200  # finished calls give back what they did not spend


def test_guest_builds_are_limited_per_address(public, at_address, monkeypatch) -> None:
    monkeypatch.setattr(settings(), "guest_daily_builds", 2)
    codes = []
    for _ in range(3):
        c = at_address("203.0.113.40")
        c.post("/api/auth/guest")
        codes.append(c.post(f"/api/projects/{project(c)}/revisions", json={"spec": SPEC}).status_code)
    assert codes == [202, 202, 429]


def test_sign_up_waits_for_the_administrator(public, at_address, fake_claude) -> None:
    c, admin = at_address(), at_address()
    c.post("/api/auth/guest")
    pid = project(c)
    assert sign_up(c, "bo@example.com").status_code == 201
    assert public[0]["kind"] == "request" and public[0]["email"] == "bo@example.com" and "#/approve?token=" in public[0]["link"]
    assert c.get("/api/me").json()["status"] == "pending"
    assert [p["id"] for p in c.get("/api/projects").json()] == [pid]  # designs made as a guest stay
    assert c.get("/api/usage").json()["ai_limit_usd"] == 10

    token = token_in(public[0])
    assert admin.post("/api/signups/lookup", json={"token": token}).json()["organization"] == "Bo Ltd"
    assert admin.post("/api/signups/lookup", json={"token": "guessed"}).status_code == 404
    assert c.get("/api/me").json()["status"] == "pending"  # opening the link decides nothing
    assert admin.post("/api/signups/decide", json={"token": token, "decision": "approved"}).status_code == 200
    assert admin.post("/api/signups/decide", json={"token": token, "decision": "declined"}).status_code == 409

    # approved, but the address is not proven yet
    assert (public[1]["kind"], public[1]["to"]) == ("approved", "bo@example.com")
    login = {"email": "bo@example.com", "password": "correct horse battery"}
    assert c.post("/api/auth/login", json=login | {"confirm": "wrong"}).status_code == 200
    assert c.get("/api/me").json()["status"] == "approved" and c.get("/api/usage").json()["ai_limit_usd"] == 10
    assert c.post("/api/auth/confirm/resend").status_code == 429
    assert at_address().post("/api/auth/login", json=login | {"password": "x", "confirm": token_in(public[1])}).status_code == 401

    assert c.post("/api/auth/login", json=login | {"confirm": token_in(public[1])}).status_code == 200
    assert c.get("/api/me").json()["status"] == "active"
    u = c.get("/api/usage").json()
    assert (u["ai_limit_usd"], u["ai_period"], u["builds_limit"]) == (25, "day", None)
    spend(c, 24)
    assert c.post("/api/interpret", json=BRIEF).status_code == 200
    spend(c, 1)
    assert c.post("/api/interpret", json=BRIEF).status_code == 429


def test_a_new_link_replaces_the_old_one(public, at_address) -> None:
    c = at_address()
    sign_up(c, "late@example.com")
    c.post("/api/signups/decide", json={"token": token_in(public[0]), "decision": "approved"})
    with transaction() as s:
        s.execute(text("update signup_requests set mailed_at = now() - interval '5 minutes'"))
    assert c.post("/api/auth/confirm/resend").status_code == 200
    login = {"email": "late@example.com", "password": "correct horse battery"}
    c.post("/api/auth/login", json=login | {"confirm": token_in(public[1])})
    assert c.get("/api/me").json()["status"] == "approved"
    c.post("/api/auth/login", json=login | {"confirm": token_in(public[2])})
    assert c.get("/api/me").json()["status"] == "active"


def test_a_declined_request_keeps_guest_access_and_frees_the_address(public, at_address) -> None:
    c = at_address()
    sign_up(c, "no@example.com")
    c.post("/api/signups/decide", json={"token": token_in(public[0]), "decision": "declined"})
    assert c.get("/api/me").json()["status"] == "declined"
    assert c.post("/api/projects", json={"name": "still here"}).status_code == 201
    assert len(public) == 1
    assert sign_up(at_address(), "no@example.com").status_code == 201


def test_nothing_is_stored_when_the_request_cannot_be_mailed(public, at_address, monkeypatch) -> None:
    from app import mail

    def broken(kind, **_):
        raise mail.MailError("down")

    c = at_address()
    with monkeypatch.context() as m:
        m.setattr(mail, "send", broken)
        assert sign_up(c, "retry@example.com").status_code == 502
    assert sign_up(c, "retry@example.com").status_code == 201


def test_sign_up_requests_are_limited_per_address(public, at_address) -> None:
    codes = [sign_up(at_address("203.0.113.90"), f"many{i}@example.com").status_code for i in range(6)]
    assert codes == [201] * 5 + [429] and len(public) == 5


def test_expired_guests_are_forgotten_but_their_spending_is_not(public, at_address, tmp_path, monkeypatch) -> None:
    c, member = at_address(), at_address()
    c.post("/api/auth/guest")
    rid, org = finished(c, tmp_path), org_of(c)
    spend(c, 3)
    assert storage.load(org, uuid.UUID(rid))
    with transaction() as s:
        total = s.scalar(text("select ai_spend_since(now() - interval '1 hour')"))
        s.execute(text("update sessions set expires_at = now() where org_id = :o"), {"o": org})
        s.execute(text("update organizations set created_at = now() - interval '20 days' where id = :o"), {"o": org})
    monkeypatch.setattr(settings(), "require_approval", False)
    sign_up(member, "keeps@example.com")
    kept = project(member)
    with transaction() as s:
        s.execute(text("update sessions set expires_at = now() - interval '1 day' where org_id = :o"), {"o": org_of(member)})
    at_address().post("/api/auth/guest")
    assert storage.load(org, uuid.UUID(rid)) is None
    with transaction(org) as s:
        assert s.scalars(select(Project)).all() == []
        assert s.scalar(text("select ai_spend_since(now() - interval '1 hour')")) == total
    member.post("/api/auth/login", json={"email": "keeps@example.com", "password": "correct horse battery"})
    assert [p["id"] for p in member.get("/api/projects").json()] == [kept]  # only guests are cleared
