"""Starts a build machine when there is work, for hosts where an idle worker would cost money.

Without ``SF_SANDBOX_IMAGE`` nothing here runs, and builds are left to workers started with
``python -m app.worker``. With it, each build gets its own Vercel Sandbox: a small virtual machine
that takes jobs until the queue is empty and is then stopped.
"""

from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, datetime, timedelta

from .config import settings

log = logging.getLogger("syntforge.launcher")
RETRY_EVERY = timedelta(minutes=5)
TRIES = 3
# What the worker needs, and nothing else: no session of the web server, no project-wide credentials.
WORKER_ENV = ("SF_DATABASE_URL", "SF_VERCEL_BLOB", "BLOB_READ_WRITE_TOKEN", "SF_MONTHLY_AI_USD", "SF_MONTHLY_AI_USD_SERVER")


class LaunchError(Exception):
    """The message is written for the person who asked for the build."""


def enabled() -> bool:
    return bool(settings().sandbox_image)


def _image() -> str:
    """Vercel tags the images of a deployment with its commit, so the build machine always matches the running app."""
    image, commit = settings().sandbox_image, os.environ.get("VERCEL_GIT_COMMIT_SHA", "")
    return image if ":" in image or "@" in image or not commit else f"{image}:{commit[:12]}"


def _name(revision_id: uuid.UUID, n: int) -> str:
    return f"build-{revision_id.hex}-{n}"


def launch(revision_id: uuid.UUID, *, needs_claude: bool, attempt: int = 0) -> None:
    from vercel.sandbox import SandboxApiError, SandboxError, SandboxResources
    from vercel.sandbox import sync as sandbox

    s = settings()
    env = {k: os.environ[k] for k in WORKER_ENV if k in os.environ}
    if needs_claude:
        env["SF_ANTHROPIC_API_KEY"] = s.anthropic_api_key.get_secret_value()
    try:
        box = sandbox.create_sandbox(
            name=_name(revision_id, attempt), image=_image(), persistent=False, region=s.sandbox_region or None,
            execution_time_limit=s.job_timeout_s, resources=SandboxResources(vcpus=s.sandbox_vcpus, memory=s.sandbox_vcpus * 2048),
        )  # fmt: skip
        box.create_command("/usr/local/bin/syntforge-worker", ["--drain"], env=env)
    except SandboxApiError as e:
        if e.status_code == 409:
            return  # another request started this attempt a moment ago
        log.error("sandbox for %s refused: %s %s", revision_id, e.status_code, e)
        if e.status_code == 402:
            raise LaunchError("This server has used its build time for the month. Builds return on the 1st.") from e
        raise LaunchError("The build machine could not be started. Try again in a minute.") from e
    except SandboxError as e:
        log.exception("sandbox for %s failed", revision_id)
        raise LaunchError("The build machine could not be started. Try again in a minute.") from e


def attempt_due(created_at: datetime, last_sign: datetime) -> int | None:
    """Which further attempt is due for an unfinished build that shows no sign of life, if any."""
    now = datetime.now(UTC)
    if now - last_sign < RETRY_EVERY:
        return None
    return int((now - created_at) / RETRY_EVERY)


def stop(revision_id: uuid.UUID, created_at: datetime, finished_at: datetime) -> None:
    """Ends the machines of a finished build. Their time limit ends them anyway if this never runs."""
    from vercel.sandbox import SandboxApiError, SandboxError
    from vercel.sandbox import sync as sandbox

    for n in range(min(int((finished_at - created_at) / RETRY_EVERY), TRIES) + 1):
        try:
            sandbox.get_sandbox(name=_name(revision_id, n)).destroy()
        except SandboxApiError as e:
            if e.status_code != 404:
                log.warning("sandbox %s was not stopped: %s", _name(revision_id, n), e)
        except SandboxError as e:
            log.warning("sandbox %s was not stopped: %s", _name(revision_id, n), e)
