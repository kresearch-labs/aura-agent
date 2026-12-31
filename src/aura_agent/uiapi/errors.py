"""Shared route-level exceptions.

Refused: 422 {"error": <engine's own reason>, "code": "refused"}.
The dispatcher in routes.py turns it into the reply.
"""

from __future__ import annotations


class Refused(Exception):
    pass
