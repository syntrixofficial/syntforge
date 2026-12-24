"""Check results shared by every validator."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class Status(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


class Domain(StrEnum):
    ELECTRICAL = "electrical"
    BOARD = "board"
    ENCLOSURE = "enclosure"
    FIRMWARE = "firmware"
    REQUIREMENTS = "requirements"


class Check(BaseModel):
    id: str
    domain: Domain
    title: str
    status: Status
    detail: str
    measured: str = ""
    limit: str = ""
    tool: str = Field(default="SyntForge rules", description="What actually produced the verdict")


class Report(BaseModel):
    checks: list[Check] = Field(default_factory=list)

    def add(
        self,
        domain: Domain,
        id_: str,
        title: str,
        ok: bool | Status,
        detail: str,
        *,
        measured: str = "",
        limit: str = "",
        tool: str = "SyntForge rules",
    ) -> Check:
        status = ok if isinstance(ok, Status) else (Status.PASS if ok else Status.FAIL)
        check = Check(
            id=id_, domain=domain, title=title, status=status, detail=detail,
            measured=measured, limit=limit, tool=tool,
        )  # fmt: skip
        self.checks.append(check)
        return check

    def count(self, status: Status) -> int:
        return sum(c.status is status for c in self.checks)

    @property
    def verdict(self) -> Status:
        """A skipped check can never be reported as a clean pass."""
        if self.count(Status.FAIL):
            return Status.FAIL
        if self.count(Status.WARN) or self.count(Status.SKIP):
            return Status.WARN
        return Status.PASS
