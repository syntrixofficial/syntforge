"""Sends single files and whole packages."""

from __future__ import annotations

import mimetypes

from fastapi import HTTPException, Response
from fastapi.responses import StreamingResponse

from . import storage


def stream(data: bytes, media_type: str, headers: dict[str, str]) -> StreamingResponse:
    """Serverless hosts cap a plain response at a few megabytes, but not a streamed one."""
    view, size = memoryview(data), 256 * 1024
    return StreamingResponse((bytes(view[i : i + size]) for i in range(0, len(data), size)), media_type=media_type, headers=headers)


def file_response(package: bytes, path: str, cache_control: str) -> Response:
    data = storage.member(package, path)
    if data is None:
        raise HTTPException(404, "There is no such file in this package.")
    kind = {".glb": "model/gltf-binary", ".stl": "model/stl"}.get(path[-4:]) or mimetypes.guess_type(path)[0] or "text/plain; charset=utf-8"
    # Generated SVG is shown through <img>; the sandbox keeps it inert if someone opens it directly.
    policy = "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    return stream(data, kind, {"content-security-policy": policy, "cache-control": cache_control})
