from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from sqlalchemy import text

from . import launcher
from .config import settings
from .db import transaction
from .examples import examples
from .routes import api
from .security import same_origin

log = logging.getLogger("syntforge.api")
app = FastAPI(title="SyntForge", docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
MAX_BODY = 256 * 1024

SECURITY_HEADERS = {
    "content-security-policy": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; "
    "connect-src 'self' blob:; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "strict-transport-security": "max-age=31536000; includeSubDomains",
    "permissions-policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def guard(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    request_id, start = uuid.uuid4().hex[:12], time.monotonic()
    try:
        if int(request.headers.get("content-length") or 0) > MAX_BODY:
            raise HTTPException(413, "This request is too large.")
        same_origin(request)
        if launcher.enabled():
            from vercel.headers import set_headers

            set_headers(request.headers)  # carries the short-lived identity Vercel gives each request
        response = await call_next(request)
    except HTTPException as e:
        response = JSONResponse({"detail": e.detail}, e.status_code)
    except Exception:
        log.exception("request %s failed", request_id)
        response = JSONResponse({"detail": f"Something went wrong on our side. Quote {request_id} if you contact support."}, 500)
    for k, v in SECURITY_HEADERS.items():
        response.headers.setdefault(k, v)
    response.headers["x-request-id"] = request_id
    if request.url.path.startswith("/api"):
        response.headers.setdefault("cache-control", "no-store")
        log.info(
            "%s %s %s %d %.0fms", request_id, request.method, request.url.path, response.status_code, (time.monotonic() - start) * 1000
        )
    return response


@app.exception_handler(RequestValidationError)
async def invalid(_: Request, e: RequestValidationError) -> JSONResponse:
    fields = [{"field": ".".join(str(p) for p in x["loc"][1:]), "message": x["msg"].removeprefix("Value error, ")} for x in e.errors()]
    return JSONResponse({"detail": "Some fields need attention.", "fields": fields}, 422)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    with transaction() as s:
        s.execute(text("select 1"))
    return {"status": "ok"}


app.include_router(examples)
app.include_router(api)

if settings().web_dir:
    root: Path = settings().web_dir.resolve()  # type: ignore[union-attr]

    @lru_cache(maxsize=1)
    def _loader() -> str:
        """Lets another page host the app with one stable script, although the built files change names with every version."""
        page = (root / "index.html").read_text()
        style = re.search(r'href="(styles-[^"]+\.css)"', page)
        script = re.search(r'src="(main-[^"]+\.js)"', page)
        if not style or not script:
            raise HTTPException(404, "Not found.")
        return (
            "const at = (name) => new URL(name, import.meta.url).href;\n"
            f"const l = Object.assign(document.createElement('link'), {{ rel: 'stylesheet', href: at('{style[1]}') }});\n"
            "await new Promise((done) => { l.onload = l.onerror = done; document.head.append(l); });\n"
            f"await import(at('{script[1]}'));\n"
        )

    @app.get("/embed.js", include_in_schema=False)
    def embed() -> Response:
        return Response(_loader(), media_type="text/javascript", headers={"cache-control": "no-cache"})

    @app.get("/{path:path}", include_in_schema=False)
    def web(path: str) -> Response:
        target = (root / path).resolve()
        if path and target.is_relative_to(root) and target.is_file():
            return FileResponse(target, headers={"cache-control": "public, max-age=31536000, immutable"} if "-" in target.name else None)
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        if settings().app_url:
            return RedirectResponse(settings().app_url, 307)
        return FileResponse(root / "index.html", headers={"cache-control": "no-cache"})
