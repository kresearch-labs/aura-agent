"""Security headers and the content policy applied to every reply.

Style-src decision from.4: 'self' (the spike showed inline styles are gone from
the built shell, so no hashes are needed).
"""

from __future__ import annotations

CONTENT_POLICY = ("default-src 'self'; script-src 'self'; style-src 'self'; "
                  "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
                  "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                  "form-action 'self'")


def security_headers() -> dict[str, str]:
    """."""
    return {
        "Content-Security-Policy": CONTENT_POLICY,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    }
