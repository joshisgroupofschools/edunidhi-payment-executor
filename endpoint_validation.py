"""Validation for the configured private Apps Script receiver URL."""
from __future__ import annotations

import re
from urllib.parse import urlsplit


_WEB_APP_PATH = re.compile(r"^/macros/s/[A-Za-z0-9_-]+/exec$")


def is_edunidhi_web_app_endpoint(value: str) -> bool:
    """Accept only an HTTPS Apps Script web-app URL, never a lookalike host."""
    try:
        parsed = urlsplit(value.strip())
        return (
            parsed.scheme == "https"
            and parsed.hostname == "script.google.com"
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and bool(_WEB_APP_PATH.fullmatch(parsed.path))
        )
    except (AttributeError, ValueError):
        return False
