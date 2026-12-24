from __future__ import annotations

import io
import json
import mimetypes
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session
from syntforge.ai.client import AIUnavailable
from syntforge.ai.drafts import Interpretation, Review
from syntforge.ai.offline import interpret_offline
from syntforge.report import Check, Report
from syntforge.spec import DeviceSpec

from . import launcher, storage
from .config import settings
from .db import transaction, use_org
from .models import AuditEntry, Invitation, LoginFailure, Membership, Organization, Project, Revision, SessionToken, UsageEvent, User
from .security import (
    COOKIE,
    Actor,
    current_actor,
    digest,
    expiry,
    hash_password,
    new_token,
    require,
    verify_password,
)  # fmt: skip
from .worker import claude

api = APIRouter(prefix="/api")


def _email(v: str) -> str:
    local, _, domain = v.strip().lower().rpartition("@")
    if not local or "." not in domain or any(c.isspace() for c in v.strip()) or len(v) > 254:
        raise ValueError("enter a full email address")
    return f"{local}@{domain}"


Email = Annotated[str, AfterValidator(_email)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Password = Annotated[str, StringConstraints(min_length=12, max_length=200)]
Role = Literal["owner", "engineer", "viewer"]
Viewer = Annotated[Actor, Depends(current_actor)]
Engineer = Annotated[Actor, Depends(require("engineer"))]
Owner = Annotated[Actor, Depends(require("owner"))]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


def audit(s: Session, a: Actor, action: str, target: str = "", **detail: Any) -> None:
    s.add(AuditEntry(org_id=a.org_id, user_id=a.user_id, action=action, target=target, detail=detail))


# ---- accounts ------------------------------------------------------------------------------------


class SignUp(Body):
    name: Name
    email: Email
    password: Password
    organization: Name


class SignIn(Body):
    email: Email
    password: str = Field(max_length=200)


def _start_session(s: Session, response: Response, user_id: uuid.UUID, org_id: uuid.UUID) -> None:
    token, stored = new_token()
    s.add(SessionToken(token_hash=stored, user_id=user_id, org_id=org_id, expires_at=expiry()))
    response.set_cookie(
        COOKIE, token, max_age=settings().session_days * 86400, httponly=True, secure=settings().cookie_secure, samesite="lax", path="/"
    )


@api.post("/auth/signup", status_code=201)
def sign_up(body: SignUp, response: Response) -> dict[str, bool]:
    if not settings().allow_signup:
        raise HTTPException(403, "This server does not take new accounts. Ask its owner for an invitation.")
    with transaction() as s:
        if s.scalar(select(User.id).where(User.email == body.email)):
            raise HTTPException(409, "An account with this email already exists. Sign in instead.")
        user = User(email=body.email, name=body.name, password_hash=hash_password(body.password))
        org = Organization(name=body.organization)
        s.add_all([user, org])
        s.flush()
        s.add(Membership(org_id=org.id, user_id=user.id, role="owner"))
        s.flush()
        _start_session(s, response, user.id, org.id)
    return {"ok": True}


@api.post("/auth/login")
def sign_in(body: SignIn, request: Request, response: Response) -> dict[str, bool]:
    ip = request.client.host if request.client else ""
    with transaction() as s:
        since = datetime.now(UTC) - timedelta(minutes=15)
        s.execute(delete(LoginFailure).where(LoginFailure.at < since))
        recent = select(func.count()).select_from(LoginFailure)
        if (s.scalar(recent.where(LoginFailure.email == body.email)) or 0) >= 10 or (
            s.scalar(recent.where(LoginFailure.ip == ip)) or 0
        ) >= 50:
            raise HTTPException(429, "Too many failed attempts. Wait 15 minutes and try again.")
        user = s.scalar(select(User).where(User.email == body.email))
        ok = verify_password(body.password, user.password_hash if user else None)
        if ok and user:
            org_id = s.scalar(select(Membership.org_id).where(Membership.user_id == user.id).order_by(Membership.created_at))
            if org_id is None:
                raise HTTPException(403, "You are not a member of any organization. Ask for a new invitation.")
            _start_session(s, response, user.id, org_id)
        else:
            s.add(LoginFailure(email=body.email, ip=ip))
    if not ok:
        raise HTTPException(401, "The email or password is wrong.")
    return {"ok": True}


@api.post("/auth/logout")
def sign_out(request: Request, response: Response, _: Viewer) -> dict[str, bool]:
    with transaction() as s:
        s.execute(delete(SessionToken).where(SessionToken.token_hash == digest(request.cookies[COOKIE])))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@api.get("/me")
def me(a: Viewer) -> dict[str, Any]:
    return {
        "name": a.name, "email": a.email, "role": a.role, "organization": a.org_name, 
        "ai": bool(settings().anthropic_api_key.get_secret_value()),
    }  # fmt: skip


# ---- usage ---------------------------------------------------------------------------------------


def _month_start() -> datetime:
    return datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _usage(s: Session, a: Actor) -> dict[str, Any]:
    start, limits = _month_start(), settings()
    builds = s.scalar(select(func.count()).select_from(Revision).where(Revision.created_at >= start, Revision.state != "error")) or 0
    ai = s.execute(
        select(UsageEvent.kind, UsageEvent.effort, func.count(), func.sum(UsageEvent.input_tokens), func.sum(UsageEvent.output_tokens),
               func.sum(UsageEvent.cost_usd)).where(UsageEvent.at >= start).group_by(UsageEvent.kind, UsageEvent.effort)
    ).all()  # fmt: skip
    return {
        "builds": builds, "builds_limit": limits.monthly_builds or None, "resets_at": (start + timedelta(days=32)).replace(day=1),
        "ai_cost_usd": round(float(sum(x[5] or 0 for x in ai)), 4), "ai_limit_usd": limits.monthly_ai_usd or None,
        "ai": [{"kind": k, "effort": e, "calls": n, "input_tokens": i, "output_tokens": o, "cost_usd": round(float(c), 4)}
               for k, e, n, i, o, c in ai],
    }  # fmt: skip


def _lock_org(s: Session, a: Actor) -> None:
    """Serialises quota decisions per organization, so parallel requests cannot slip past a limit."""
    s.execute(text("select pg_advisory_xact_lock(hashtextextended(:org, 0))"), {"org": str(a.org_id)})


def _check_ai_budget(a: Actor) -> None:
    with transaction(a.org_id) as s:
        u = _usage(s, a)
        total = settings().monthly_ai_usd_server
        if total and (s.scalar(select(func.ai_spend_since(_month_start()))) or 0) >= total:
            raise HTTPException(
                429, "This server has reached its monthly limit for Claude. Fill in the spec by hand; everything else still works."
            )
    if u["ai_limit_usd"] and u["ai_cost_usd"] >= u["ai_limit_usd"]:
        raise HTTPException(
            429, "Your team has reached this server's monthly limit for Claude. Fill in the spec by hand; everything else still works."
        )


@api.get("/usage")
def usage(a: Viewer) -> dict[str, Any]:
    with transaction(a.org_id) as s:
        return _usage(s, a)


# ---- designs -------------------------------------------------------------------------------------


class Brief(Body):
    brief: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=8000)]


@api.post("/interpret")
def interpret(body: Brief, a: Engineer) -> Interpretation:
    client = claude(a.org_id)
    if client is None:
        return interpret_offline(body.brief)
    _check_ai_budget(a)
    try:
        return client.interpret(body.brief)
    except AIUnavailable as e:
        result = interpret_offline(body.brief)
        result.assumptions[0] = f"{e}. This draft was read by keyword matching instead, so check every field."
        return result


@api.get("/spec-schema")
def spec_schema() -> dict[str, Any]:
    return DeviceSpec.model_json_schema()


class NewProject(Body):
    name: Name
    brief: Annotated[str, StringConstraints(max_length=8000)] = ""


def _revision_row(r: Revision) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for c in (r.report or {}).get("checks", []):
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    return {
        "id": r.id, "number": r.number, "state": r.state, "verdict": r.verdict, "stages": r.stages, "counts": counts, "error": r.error,
        "created_at": r.created_at, "finished_at": r.finished_at, "approved_at": r.approved_at,
    }  # fmt: skip


@api.get("/projects")
def list_projects(a: Viewer) -> list[dict[str, Any]]:
    with transaction(a.org_id) as s:
        rows = s.scalars(select(Project).order_by(Project.created_at.desc()).limit(500)).all()
        latest = {
            r.project_id: r
            for r in s.scalars(select(Revision).ext(distinct_on(Revision.project_id)).order_by(Revision.project_id, Revision.number.desc()))
        }
        return [
            {"id": p.id, "name": p.name, "brief": p.brief, "created_at": p.created_at,
             "latest": _revision_row(latest[p.id]) if p.id in latest else None}
            for p in rows
        ]  # fmt: skip


@api.post("/projects", status_code=201)
def create_project(body: NewProject, a: Engineer) -> dict[str, Any]:
    with transaction(a.org_id) as s:
        p = Project(id=uuid.uuid4(), org_id=a.org_id, name=body.name, brief=body.brief, created_by=a.user_id)
        s.add(p)
        audit(s, a, "project.created", str(p.id), name=p.name)
        return {"id": p.id}


def _project(s: Session, project_id: uuid.UUID) -> Project:
    p = s.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "This project does not exist, or you do not have access to it.")
    return p


@api.get("/projects/{project_id}")
def get_project(project_id: uuid.UUID, a: Viewer) -> dict[str, Any]:
    with transaction(a.org_id) as s:
        p = _project(s, project_id)
        revisions = s.scalars(select(Revision).where(Revision.project_id == p.id).order_by(Revision.number.desc())).all()
        return {"id": p.id, "name": p.name, "brief": p.brief, "revisions": [_revision_row(r) for r in revisions]}


class NewRevision(Body):
    spec: DeviceSpec
    feature_request: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""


@api.post("/projects/{project_id}/revisions", status_code=202)
def create_revision(project_id: uuid.UUID, body: NewRevision, a: Engineer) -> dict[str, Any]:
    if body.feature_request:
        _check_ai_budget(a)
    with transaction(a.org_id) as s:
        _lock_org(s, a)
        p = _project(s, project_id)
        u = _usage(s, a)
        if u["builds_limit"] and u["builds"] >= u["builds_limit"]:
            raise HTTPException(
                429, f"This server allows {u['builds_limit']} builds a month per team. The count resets on {u['resets_at']:%-d %B}."
            )
        number = (s.scalar(select(func.max(Revision.number)).where(Revision.project_id == p.id)) or 0) + 1
        r = Revision(id=uuid.uuid4(), org_id=a.org_id, project_id=p.id, number=number, spec=body.spec.model_dump(mode="json"),
                     feature_request=body.feature_request, stages={}, created_by=a.user_id)  # fmt: skip
        s.add(r)
        audit(s, a, "revision.requested", str(r.id), project=p.name, number=number)
        revision_id = r.id
    if launcher.enabled():
        _launch(revision_id, a, body.feature_request)
    return {"id": revision_id, "number": number}


def _launch(revision_id: uuid.UUID, a: Actor, feature_request: str, attempt: int = 0) -> None:
    try:
        launcher.launch(revision_id, needs_claude=bool(feature_request), attempt=attempt)
    except launcher.LaunchError as e:
        with transaction(a.org_id) as s:
            r = _revision(s, revision_id)
            if r.state == "queued":
                r.state, r.error, r.finished_at = "error", str(e), datetime.now(UTC)


def _look_after(r: Revision, a: Actor) -> None:
    """On-demand machines have no supervisor, so whoever watches the build restarts a lost one and ends a finished one."""
    now = datetime.now(UTC)
    if r.finished_at:
        if now - r.finished_at < timedelta(minutes=2):
            launcher.stop(r.id, r.created_at, r.finished_at)
        return
    attempt = launcher.attempt_due(r.created_at, r.heartbeat_at or r.created_at)
    if attempt is None:
        return
    if attempt <= launcher.TRIES:
        _launch(r.id, a, r.feature_request, attempt)
    else:
        with transaction(a.org_id) as s:
            lost = _revision(s, r.id)
            if lost.state in ("queued", "running"):
                lost.state, lost.error, lost.finished_at = "error", "The build machine stopped responding. Start the build again.", now


def _revision(s: Session, revision_id: uuid.UUID) -> Revision:
    r = s.get(Revision, revision_id)
    if r is None:
        raise HTTPException(404, "This revision does not exist, or you do not have access to it.")
    return r


@api.get("/revisions/{revision_id}")
def get_revision(revision_id: uuid.UUID, a: Viewer) -> dict[str, Any]:
    with transaction(a.org_id) as s:
        r = _revision(s, revision_id)
        approver = s.scalar(select(User.name).where(User.id == r.approved_by)) if r.approved_by else None
        answer = {
            **_revision_row(r), "project_id": r.project_id, "spec": r.spec, "feature_request": r.feature_request, "report": r.report,
            "review": r.review, "approved_by": approver, "approval_note": r.approval_note,
        }  # fmt: skip
    if launcher.enabled():
        _look_after(r, a)
    return answer


def _stream(data: bytes, media_type: str, headers: dict[str, str]) -> StreamingResponse:
    """Serverless hosts cap a plain response at a few megabytes, but not a streamed one."""
    view, size = memoryview(data), 256 * 1024
    return StreamingResponse((bytes(view[i : i + size]) for i in range(0, len(data), size)), media_type=media_type, headers=headers)


def _package(revision_id: uuid.UUID, a: Actor) -> tuple[Revision, bytes]:
    with transaction(a.org_id) as s:
        r = _revision(s, revision_id)
    data = storage.load(a.org_id, revision_id) if r.state == "done" else None
    if data is None:
        raise HTTPException(404, "This revision has no files yet.")
    return r, data


@api.get("/revisions/{revision_id}/files")
def list_files(revision_id: uuid.UUID, a: Viewer) -> list[dict[str, Any]]:
    return storage.listing(_package(revision_id, a)[1])


@api.get("/revisions/{revision_id}/files/{path:path}")
def get_file(revision_id: uuid.UUID, path: str, a: Viewer) -> Response:
    data = storage.member(_package(revision_id, a)[1], path)
    if data is None:
        raise HTTPException(404, "There is no such file in this package.")
    kind = {".glb": "model/gltf-binary", ".stl": "model/stl"}.get(path[-4:]) or mimetypes.guess_type(path)[0] or "text/plain; charset=utf-8"
    # Generated SVG is shown through <img>; the sandbox keeps it inert if someone opens it directly.
    headers = {
        "content-security-policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
        "cache-control": "private, max-age=3600",
    }
    return _stream(data, kind, headers)


@api.get("/revisions/{revision_id}/package.zip")
def download(revision_id: uuid.UUID, a: Viewer) -> Response:
    r, data = _package(revision_id, a)
    approved = r.approved_at is not None
    root = zipfile.ZipFile(io.BytesIO(data)).namelist()[0].split("/", 1)[0]
    buffer = io.BytesIO(data)
    with zipfile.ZipFile(buffer, "a", zipfile.ZIP_DEFLATED) as z:
        if approved:
            z.writestr(f"{root}/RELEASE.json", json.dumps({"approved_at": r.approved_at.isoformat(), "note": r.approval_note}, indent=2))  # type: ignore[union-attr]
        else:
            z.writestr(f"{root}/DRAFT.txt", "This package has not been approved for release by an engineer.\n")
    with transaction(a.org_id) as s:
        audit(s, a, "package.downloaded", str(revision_id), approved=approved)
    name = f"{root}-r{r.number}-{'released' if approved else 'draft'}.zip"
    return _stream(buffer.getvalue(), "application/zip", {"content-disposition": f'attachment; filename="{name}"'})


class Approval(Body):
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


@api.post("/revisions/{revision_id}/approve")
def approve(revision_id: uuid.UUID, body: Approval, a: Engineer) -> dict[str, bool]:
    with transaction(a.org_id) as s:
        r = s.get(Revision, revision_id, with_for_update=True)
        if r is None:
            raise HTTPException(404, "This revision does not exist, or you do not have access to it.")
        if r.state != "done" or r.verdict not in ("pass", "warn"):
            raise HTTPException(409, "Only a finished revision without failed checks can be released.")
        if r.approved_at:
            raise HTTPException(409, "This revision is already released.")
        r.approved_by, r.approved_at, r.approval_note = a.user_id, datetime.now(UTC), body.note
        audit(s, a, "revision.released", str(r.id), number=r.number, note=body.note)
    return {"ok": True}


@api.post("/revisions/{revision_id}/review")
def review(revision_id: uuid.UUID, a: Engineer) -> dict[str, Any]:
    client = claude(a.org_id, revision_id)
    if client is None:
        raise HTTPException(503, "Design review needs a Claude API key, which is not configured on this server.")
    _check_ai_budget(a)
    with transaction(a.org_id) as s:
        r = _revision(s, revision_id)
        if r.state != "done" or not r.report:
            raise HTTPException(409, "Wait for the build to finish before asking for a review.")
    report = Report(checks=[Check.model_validate(c) for c in r.report["checks"]])
    try:
        found, effort, reason = client.review(DeviceSpec.model_validate(r.spec), report)
    except AIUnavailable as e:
        raise HTTPException(502, f"{e}. Try again in a minute.") from e
    stored = Review.model_dump(found) | {"effort": effort.value, "effort_reason": reason}
    with transaction(a.org_id) as s:
        _revision(s, revision_id).review = stored
        audit(s, a, "revision.reviewed", str(revision_id), effort=effort.value)
    return stored


# ---- team ----------------------------------------------------------------------------------------


@api.get("/team")
def team(a: Viewer) -> dict[str, Any]:
    with transaction() as s:
        members = s.execute(
            select(User.id, User.name, User.email, Membership.role)
            .join(Membership, Membership.user_id == User.id).where(Membership.org_id == a.org_id).order_by(User.name)
        ).all()  # fmt: skip
        pending = s.scalars(
            select(Invitation).where(Invitation.org_id == a.org_id, Invitation.accepted_at.is_(None), Invitation.expires_at > func.now())
        ).all()
        return {
            "members": [{"id": i, "name": n, "email": e, "role": r} for i, n, e, r in members],
            "invitations": [{"id": i.id, "email": i.email, "role": i.role, "expires_at": i.expires_at} for i in pending],
        }  # fmt: skip


class Invite(Body):
    email: Email
    role: Role


@api.post("/team/invitations", status_code=201)
def invite(body: Invite, a: Owner) -> dict[str, str]:
    token, stored = new_token()
    with transaction(a.org_id) as s:
        _lock_org(s, a)
        s.execute(delete(Invitation).where(Invitation.org_id == a.org_id, Invitation.email == body.email, Invitation.accepted_at.is_(None)))
        s.add(
            Invitation(
                org_id=a.org_id, email=body.email, role=body.role, token_hash=stored, expires_at=datetime.now(UTC) + timedelta(days=7)
            )
        )
        audit(s, a, "member.invited", body.email, role=body.role)
    return {"link": f"{settings().public_origin}/join#{token}"}  # in the fragment, so it never reaches server logs


class Join(Body):
    token: str = Field(max_length=100)
    name: Name
    password: Password


@api.post("/auth/join", status_code=201)
def join(body: Join, response: Response) -> dict[str, bool]:
    with transaction() as s:
        i = s.scalar(
            select(Invitation).where(Invitation.token_hash == digest(body.token), Invitation.accepted_at.is_(None),
                                     Invitation.expires_at > func.now()).with_for_update()
        )  # fmt: skip
        if i is None:
            raise HTTPException(404, "This invitation has expired or was already used. Ask for a new one.")
        user = s.scalar(select(User).where(User.email == i.email))
        if user and not verify_password(body.password, user.password_hash):
            raise HTTPException(401, "You already have an account with this email. Enter its password to join.")
        if user is None:
            user = User(email=i.email, name=body.name, password_hash=hash_password(body.password))
            s.add(user)
            s.flush()
        if not s.get(Membership, (i.org_id, user.id)):
            s.add(Membership(org_id=i.org_id, user_id=user.id, role=i.role))
        i.accepted_at = datetime.now(UTC)
        s.flush()
        use_org(s, i.org_id)
        s.add(AuditEntry(org_id=i.org_id, user_id=user.id, action="member.joined", target=user.email))
        _start_session(s, response, user.id, i.org_id)
    return {"ok": True}


@api.delete("/team/members/{user_id}")
def remove_member(user_id: uuid.UUID, a: Owner) -> dict[str, bool]:
    with transaction(a.org_id) as s:
        _lock_org(s, a)
        m = s.get(Membership, (a.org_id, user_id))
        if m is None:
            raise HTTPException(404, "This person is not in your team.")
        owners = (
            s.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == a.org_id, Membership.role == "owner")) or 0
        )
        if m.role == "owner" and owners == 1:
            raise HTTPException(409, "A team needs at least one owner. Make someone else an owner first.")
        s.delete(m)
        s.execute(delete(SessionToken).where(SessionToken.user_id == user_id, SessionToken.org_id == a.org_id))
        audit(s, a, "member.removed", str(user_id))
    return {"ok": True}


@api.get("/audit")
def audit_trail(a: Owner) -> list[dict[str, Any]]:
    with transaction(a.org_id) as s:
        rows = s.execute(
            select(AuditEntry, User.name).outerjoin(User, User.id == AuditEntry.user_id).order_by(AuditEntry.at.desc()).limit(200)
        ).all()
        return [{"at": e.at, "who": n or "System", "action": e.action, "target": e.target, "detail": e.detail} for e, n in rows]
