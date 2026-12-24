"""Finished designs that everyone may open, guests and visitors included.

They ship with the app as files, so they cost nothing to show and never mix with anyone's own designs.
Rebuild one with ``deploy/make_example.py``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse

from . import storage
from .files import file_response, stream

FOLDER = Path(__file__).parent / "gallery"
CACHE = {"cache-control": "public, max-age=300, s-maxage=3600"}

examples = APIRouter(prefix="/api/examples")


@lru_cache(maxsize=1)
def _all() -> dict[str, dict[str, Any]]:
    """In the order of ``order.json``, which decides what people see first."""
    order: list[str] = json.loads((FOLDER / "order.json").read_text())
    return {slug: json.loads((FOLDER / slug / "example.json").read_text()) for slug in order}


def _example(slug: str) -> dict[str, Any]:
    found = _all().get(slug)
    if found is None:
        raise HTTPException(404, "This example does not exist.")
    return found


def _package(slug: str) -> Path:
    _example(slug)  # only names from order.json ever reach the file system
    return FOLDER / slug / "package.zip"


def _row(slug: str, e: dict[str, Any]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for c in e["report"]["checks"]:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    at = f"{e['date']}T00:00:00Z"
    return {
        "id": f"example-{slug}", "number": 1, "state": "done", "verdict": e["report"]["verdict"], "stages": {}, "counts": counts,
        "error": None, "created_at": at, "finished_at": at, "approved_at": None,
    }  # fmt: skip


@examples.get("")
def list_examples(response: Response) -> list[dict[str, Any]]:
    response.headers.update(CACHE)
    return [
        {"id": f"example-{slug}", "name": e["spec"]["name"], "brief": e["brief"], "board_mm": e["report"]["summary"]["board_mm"],
         "latest": _row(slug, e)}
        for slug, e in _all().items()
    ]  # fmt: skip


@examples.get("/{slug}")
def get_example(slug: str, response: Response) -> dict[str, Any]:
    e = _example(slug)
    response.headers.update(CACHE)
    return {
        **_row(slug, e), "project_id": f"example-{slug}", "brief": e["brief"], "spec": e["spec"], "feature_request": "", "report": e["report"],
        "review": e["review"], "approved_by": None, "approval_note": None,
    }  # fmt: skip


@examples.get("/{slug}/picture.jpg")
def picture(slug: str) -> Response:
    _example(slug)
    return FileResponse(FOLDER / slug / "picture.jpg", headers=CACHE)


@examples.get("/{slug}/files")
def files(slug: str, response: Response) -> list[dict[str, Any]]:
    package = _package(slug).read_bytes()
    response.headers.update(CACHE)
    return storage.listing(package)


@examples.get("/{slug}/files/{path:path}")
def one_file(slug: str, path: str) -> Response:
    return file_response(_package(slug).read_bytes(), path, CACHE["cache-control"])


@examples.get("/{slug}/package.zip")
def download(slug: str) -> Response:
    return stream(_package(slug).read_bytes(), "application/zip",
                  {"content-disposition": f'attachment; filename="{slug}-example.zip"', **CACHE})  # fmt: skip
