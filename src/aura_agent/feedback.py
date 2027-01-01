"""feedback.py — The visible feedback loop.

Feedback [text] → a yes/no question → a copy kept on this computer
(feedback-bundles/) → the project's GitHub form in the browser, filled in with
the text, Aura's version, the system and the model's name. The person reads it,
changes it and presses Create; Aura never posts it. Paths and secrets are
removed before anything is written or opened. Telemetry stays OFF.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path


def _scrub(text: str) -> str:
    """No absolute paths, no token-shaped strings, at WRITE time."""
    # Windows first: a quoted path may hold spaces, a bare one ends at a space
    out = re.sub(r"""(["'`])(?:[A-Za-z]:[\\/]|\\\\)[^"'`\n]*\1""", "<path>", str(text))
    out = re.sub(r"(?<!\w)(?:[A-Za-z]:[\\/]|\\\\\w)[^\s\"'`<>|]*", "<path>", out)
    out = re.sub(r"(?<![\w])(?<!https:/)(?<!http:/)(/[A-Za-z0-9._-]+){2,}", "<path>", out)
    out = re.sub(r"\b(sk-|AKIA|gh[pousr]_|xox[baprs]-)[A-Za-z0-9_-]{8,}\b",
                 "[REDACTED]", out)
    out = re.sub(r"(?i)\b(\w*(?:api[_-]?key|secret|password|token)\w*\s*[=:]"
                 r"\s*)[\"']?[^\s\"']{8,}", r"\1[REDACTED]", out)
    return out


def collect_bundle(text: str, eng, version: str, profile: str,
                   os_name: str) -> dict:
    t = _scrub(text)
    return {
        "text": t,
        "version": version,
        "profile": profile,
        "os": os_name,
        "ts": round(time.time(), 3),
    }


def write_bundle(eng, bundle: dict) -> Path:
    d = Path(eng) / "feedback-bundles"
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"fb-{int(time.time() * 1000)}.json"
    dest.write_text(json.dumps(bundle, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    return dest


MAX_URL = 6_000          # GitHub refuses very long addresses


def system_name() -> str:
    """The system in plain words."""
    import platform
    name = platform.system()
    if name == "Linux":
        if Path("/.dockerenv").exists():
            return "Docker"
        return "WSL" if "microsoft" in platform.release().lower() else "Linux"
    return {"Windows": "Windows", "Darwin": "macOS"}.get(name, "Other")


def form_url(text: str, version: str, os_name: str, model: str = "") -> tuple[str, bool]:
    """(the GitHub form filled in, whether the text had to be cut)."""
    from urllib.parse import urlencode
    from .updater import DEFAULT_REPO
    words = _scrub(text).strip()
    title = words.splitlines()[0][:70] if words else ""
    body, cut = words, False
    while True:
        fields = {"template": "bug_report.yml", "title": title,
                  "what": body + (" …" if cut else ""), # GitHub fills text boxes only, not its System list
                  "version": f"Aura v{version} on {os_name}", "model": _scrub(model)}
        url = f"https://github.com/{DEFAULT_REPO}/issues/new?" + urlencode(fields)
        if len(url) <= MAX_URL or not body:
            return url, cut
        body, cut = body[:int(len(body) * .8)], True


def idea_url(text: str, version: str, os_name: str) -> tuple[str, bool]:
    """(the Ideas page with a new post filled in, whether the text had to be cut)."""
    from urllib.parse import urlencode
    from .updater import DEFAULT_REPO
    words = _scrub(text).strip()
    title, body, cut = words.splitlines()[0][:70] if words else "", words, False
    while True:
        url = f"https://github.com/{DEFAULT_REPO}/discussions/new?" + urlencode(
            {"category": "ideas", "title": title,
             "body": body + (" …" if cut else "") + f"\n\nAura v{version} on {os_name}"})
        if len(url) <= MAX_URL or not body:
            return url, cut
        body, cut = body[:int(len(body) * .8)], True


def feedback_flow(text: str, eng, version: str, profile: str, model: str = "",
                  consent: bool = True, open_page=None, idea: bool = False) -> dict:
    """The /feedback flow → {ok, opened, url, cut, saved}."""
    if not consent:
        return {"ok": False}
    os_name = system_name()
    saved = write_bundle(eng, collect_bundle(text=text, eng=eng, version=version,
                                             profile=profile, os_name=os_name))
    url, cut = (idea_url(text, version, os_name) if idea
                else form_url(text, version, os_name, model))
    try:
        import webbrowser
        opened = bool((open_page or webbrowser.open)(url))
    except Exception:                        # noqa: BLE001 - no browser here: show the address
        opened = False
    return {"ok": True, "opened": opened, "url": url, "cut": cut, "saved": str(saved)}
