from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from .config import settings
from .db import transaction
from .models import Membership, Organization, SessionToken, User

COOKIE = "sf_session"
_hasher = PasswordHasher()
_DUMMY = _hasher.hash("timing equaliser")
ROLES = {"viewer": 0, "engineer": 1, "owner": 2}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored: str | None) -> bool:
    """Takes the same time for unknown accounts, so response time does not reveal who has one."""
    try:
        ok = _hasher.verify(stored or _DUMMY, password)
    except Argon2Error:
        return False
    return ok and stored is not None


def new_token() -> tuple[str, str]:
    """(value for the holder, digest for the database)"""
    token = secrets.token_urlsafe(32)
    return token, digest(token)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def expiry() -> datetime:
    return datetime.now(UTC) + timedelta(days=settings().session_days)


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    org_id: uuid.UUID
    role: str
    email: str
    name: str
    org_name: str
    status: str
    client: str | None  # set for everyone without an approved account, whose limits count per network address

    @property
    def active(self) -> bool:
        return self.status == "active"


def client_key(request: Request) -> str:
    """Names a network address without storing it. One IPv6 connection owns a whole /64, so that counts as one address."""
    ip = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(ip)
        if address.version == 6:
            address = address.ipv4_mapped or ipaddress.ip_network(f"{ip}/64", strict=False).network_address  # type: ignore[union-attr]
        ip = str(address)
    except ValueError:
        pass
    return hmac.new(settings().database_url.encode(), ip.encode(), hashlib.sha256).hexdigest()


def find_actor(request: Request) -> Actor | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with transaction() as s:
        row = s.execute(
            select(User, Organization, Membership.role)
            .join(SessionToken, SessionToken.user_id == User.id)
            .join(Organization, Organization.id == SessionToken.org_id)
            .join(Membership, (Membership.user_id == User.id) & (Membership.org_id == Organization.id))
            .where(SessionToken.token_hash == digest(token), SessionToken.expires_at > datetime.now(UTC))
        ).first()
    if not row:
        return None
    user, org, role = row
    client = None if org.status == "active" else client_key(request)
    return Actor(user.id, org.id, role, user.email, user.name, org.name, org.status, client)


def current_actor(request: Request) -> Actor:
    actor = find_actor(request)
    if actor is None:
        ended = COOKIE in request.cookies
        raise HTTPException(401, "Your session has ended. Sign in again." if ended else "Sign in to continue.")
    return actor


def require(role: str):
    def check(actor: Actor = Depends(current_actor)) -> Actor:
        if ROLES[actor.role] < ROLES[role]:
            raise HTTPException(403, f"This needs the {role} role. Ask an owner of {actor.org_name}.")
        return actor

    return check


def same_origin(request: Request) -> None:
    """Blocks cross-site form posts: state-changing requests must come from our own pages."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    allowed = settings().public_origin.rstrip("/")
    if (origin and origin.rstrip("/") != allowed) or request.headers.get("x-requested-with") != "syntforge":
        raise HTTPException(403, "This request did not come from the SyntForge app.")
