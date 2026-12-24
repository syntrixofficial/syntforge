"""Hands account emails to whatever sends mail for this server.

The endpoint gets ``{"kind", "to", ...}`` as JSON with a bearer token and owns the wording, so a leaked token
cannot be used to send arbitrary text. ``request`` goes to the endpoint's own administrator address.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

from .config import settings

log = logging.getLogger("syntforge.mail")


class MailError(Exception):
    pass


def send(kind: str, **fields: str) -> None:
    s = settings()
    request = urllib.request.Request(  # noqa: S310 - the address comes from this server's own settings
        s.mail_url, json.dumps({"kind": kind, **fields}).encode(), method="POST",
        headers={"content-type": "application/json", "authorization": f"Bearer {s.mail_token.get_secret_value()}", "user-agent": "SyntForge"},
    )  # fmt: skip
    try:
        with urllib.request.urlopen(request, timeout=15) as r:  # noqa: S310
            r.read()
    except (urllib.error.URLError, TimeoutError) as e:
        log.error("mail %s was not accepted: %s", kind, e)
        raise MailError(str(e)) from e
