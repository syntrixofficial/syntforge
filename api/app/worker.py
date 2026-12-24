"""Build worker. Run as many as needed: ``python -m app.worker``."""

from __future__ import annotations

import logging
import signal
import sys
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, text, update
from syntforge.ai.client import AIUnavailable, Claude
from syntforge.ai.policy import Usage
from syntforge.pipeline import Customize, StageError, build, make_zip
from syntforge.spec import DeviceSpec

from . import storage
from .config import settings
from .db import transaction
from .models import AIHold, Revision, UsageEvent

log = logging.getLogger("syntforge.worker")
HEARTBEAT_S, STALE = 15, "2 minutes"
MAX_ATTEMPTS = 2


def record_ai(org_id: uuid.UUID, revision_id: uuid.UUID | None, u: Usage, client: str | None = None) -> None:
    with transaction(org_id) as s:
        s.add(UsageEvent(org_id=org_id, revision_id=revision_id, kind=f"ai.{u.task}", effort=u.effort,
                         input_tokens=u.input_tokens + u.cache_read_tokens + u.cache_write_tokens, output_tokens=u.output_tokens,
                         cost_usd=u.cost_usd, client=client))  # fmt: skip


def claude(org_id: uuid.UUID, revision_id: uuid.UUID | None = None, client: str | None = None) -> Claude | None:
    key = settings().anthropic_api_key.get_secret_value()
    if not key:
        return None
    import anthropic

    return Claude(anthropic.Anthropic(api_key=key, max_retries=3), on_usage=lambda u: record_ai(org_id, revision_id, u, client))


def claim() -> tuple[uuid.UUID, uuid.UUID] | None:
    with transaction() as s:
        row = s.execute(text("select * from claim_revision(cast(:stale as interval), :n)"), {"stale": STALE, "n": MAX_ATTEMPTS}).first()
        return (row[0], row[1]) if row else None


def _save(org_id: uuid.UUID, revision_id: uuid.UUID, **values: Any) -> None:
    with transaction(org_id) as s:
        s.execute(update(Revision).where(Revision.id == revision_id).values(**values))


def run_one(revision_id: uuid.UUID, org_id: uuid.UUID) -> None:
    with transaction(org_id) as s:
        r = s.get_one(Revision, revision_id)
        spec, number, request, client = DeviceSpec.model_validate(r.spec), r.number, r.feature_request, r.client
    stages: dict[str, Any] = {}
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(HEARTBEAT_S):
            with transaction(org_id) as s:
                s.execute(text("update revisions set heartbeat_at = now() where id = :id"), {"id": revision_id})

    def progress(stage: str, state: str) -> None:
        stages[stage] = state
        _save(org_id, revision_id, stages=dict(stages))

    threading.Thread(target=beat, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="sf-build-") as tmp:
            out = Path(tmp) / spec.slug
            result = build(spec, out, revision=str(number), progress=progress, customize=_customizer(org_id, revision_id, request, client))
            storage.save(org_id, revision_id, make_zip(out, spec.slug))
            report = {"verdict": result.verdict, "summary": result.summary, "timings_s": result.timings,
                      "checks": [c.model_dump(mode="json") for c in result.report.checks]}  # fmt: skip
        _save(org_id, revision_id, state="done", verdict=str(result.verdict), report=report, finished_at=datetime.now(UTC), error=None)
        log.info("revision %s finished: %s", revision_id, result.verdict)
    except Exception:
        log.exception("revision %s crashed", revision_id)
        _save(org_id, revision_id, state="error", finished_at=datetime.now(UTC),
              error="The build crashed. The details are in our log and this build is not counted.")  # fmt: skip
    finally:
        stop.set()
        if request:
            with transaction() as s:
                s.execute(delete(AIHold).where(AIHold.revision_id == revision_id))


def _customizer(org_id: uuid.UUID, revision_id: uuid.UUID, request: str, who: str | None) -> Customize | None:
    if not request.strip():
        return None

    def customize(parameters: str, validate):
        client = claude(org_id, revision_id, who)
        if client is None:
            raise StageError("Custom case features need a Claude API key, which is not configured on this server.")
        try:
            hooks, _ = client.custom_feature(request, parameters, validate)
        except AIUnavailable as e:
            raise StageError(str(e)) from e
        return hooks

    return customize


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    running = True

    def finish(*_: object) -> None:
        nonlocal running
        running = False  # the current build completes; an interrupted one is reclaimed by its stale heartbeat

    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    drain = "--drain" in sys.argv[1:]  # leave once the queue is empty
    log.info("worker ready")
    while running:
        job = claim()
        if job:
            run_one(*job)
        elif drain:
            break
        else:
            time.sleep(1)


if __name__ == "__main__":
    main()
