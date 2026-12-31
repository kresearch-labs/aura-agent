"""Gate: one-time code sign-in, cookie plus custom header, Host and Origin pinning.

The exact shape of plan E.5 — every request passes the same ordered checks
(check order: Host → Origin → (/open: code) → signed in → method →
content type → size → schema).
"""

from __future__ import annotations

import hmac
import secrets
import time


def _same_secret(candidate: str, expected: str) -> bool:
    try:
        return hmac.compare_digest(candidate, expected)
    except TypeError:
        # Header strings must be ASCII for compare_digest; malformed non-ASCII
        # credentials are refused, not converted into an internal server error.
        return False


class Gate:
    def __init__(self, port: int):
        self.port = port
        # Browsers share cookies between ports of one host: with two projects
        # open, one name would sign the first window out.
        self.cookie_name = f"aura_app_{port}"
        self.secret = secrets.token_urlsafe(32)
        # Independent CLI processes use this loopback credential, not the
        # browser cookie or the single-use /open code. It is persisted only
        # through the existing profile key store by the launcher.
        self.attach_token = secrets.token_urlsafe(32)
        self._codes: dict[str, float] = {}

    def new_code(self) -> str:
        """60 s, single use."""
        c = secrets.token_urlsafe(24)
        self._codes[c] = time.monotonic() + 60
        return c

    def take_code(self, c: str) -> bool:
        exp = self._codes.pop(c, None)   # Single use even if the clock was off
        return exp is not None and time.monotonic() <= exp

    def peek_code(self, c: str) -> bool:
        """Check /open authentication before method validation without spending it."""
        exp = self._codes.get(c)
        return exp is not None and time.monotonic() <= exp

    def host_ok(self, host: str | None) -> bool:
        # full host:port pin — anything else to a loopback port IS a rebind
        return host in {f"127.0.0.1:{self.port}", f"localhost:{self.port}",
                        f"[::1]:{self.port}"}

    def origin_ok(self, origin: str | None) -> bool:
        # a missing Origin passes (non-browser clients send none); a present
        # one must be the exact host we serve on
        return origin is None or origin in {f"http://127.0.0.1:{self.port}",
                                            f"http://localhost:{self.port}",
                                            f"http://[::1]:{self.port}"}

    def attach_ok(self, authorization: str | None) -> bool:
        """Authenticate a same-user CLI without sending a browser credential."""
        scheme, _, token = (authorization or "").partition(" ")
        return (scheme == "Bearer" and bool(token)
                and _same_secret(token, self.attach_token))

    def signed_in(self, cookie_value: str | None, header: str | None) -> bool:
        return (bool(cookie_value) and _same_secret(cookie_value, self.secret)
                and header == "1")

    def cookie(self) -> str:
        return f"{self.cookie_name}={self.secret}; HttpOnly; SameSite=Strict; Path=/"

    def cookie_of(self, header_cookie: str | None) -> str | None:
        """This app's own cookie value out of a Cookie header (exact match only)."""
        if not header_cookie:
            return None
        for part in header_cookie.split(";"):
            part = part.strip()
            if part.startswith(self.cookie_name + "="):
                return part[len(self.cookie_name) + 1:]
        return None
