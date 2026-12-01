"""The dead-port card.

When the model server's port has nothing listening, a connect failure burns its
retries and dies as "stopped: The model is unreachable…". This module turns
that dead end into one honest card: start it (the exact command, shown — not
launched behind your back), or switch to a model setup whose server answers
right now. Local loopback ports only: elsewhere "nothing is listening" is not
the user's dial to turn.
"""
import socket
from urllib.parse import urlsplit

# Port → (human label, the command that starts it). Mirrors the presets in
# config.PROFILES — the address book, not a new one.
KNOWN_SERVERS = {
    11434: ("ollama", "ollama serve"),
    1234: ("LM Studio", "open LM Studio and enable the local server"),
    8000: ("vLLM", "vllm serve <model> --port 8000"),
    8080: ("llama.cpp", "llama-server -m <model> --port 8080"),
}


def split_base(base_url: str) -> tuple[str, int] | None:
    """(host, port) of an http(s) base_url; None when it isn't one."""
    try:
        u = urlsplit(base_url or "")
        if u.scheme not in ("http", "https") or not u.hostname:
            return None
        return u.hostname, u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        return None


def _local(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def probe(host: str, port: int, timeout: float = 0.75) -> bool:
    """Can something there answer a connect? One connect attempt, no data."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def classify(base_url: str) -> dict | None:
    """The card's facts for a LOCAL base_url; None means 'no card'
    (remote or malformed — the plain error line already says what it can)."""
    hp = split_base(base_url)
    if hp is None or not _local(hp[0]):
        return None
    host, port = hp
    label, start = KNOWN_SERVERS.get(port, (None, None))
    return {"host": host, "port": port, "label": label, "start": start}


def is_dead_connect(error_text: str) -> bool:
    """Refused-shaped failure (the wording unreachable_message uses,
    plus the raw errno text it quotes)."""
    low = str(error_text or "").lower()
    return "refused" in low or "nothing is answering" in low


def alive_alternates(current: str, profiles: dict) -> list[tuple[str, str]]:
    """Saved model setups whose LOCAL server answers right now, excluding
    the dead one. [(name, base_url)]. Remote setups are not candidates
    here: this card exists because a local port is dark, and a cloud URL
    has no port the user can start."""
    out = []
    for name, cfg in (profiles or {}).items():
        url = (cfg or {}).get("base_url") or ""
        if not url or url == current:
            continue
        hp = split_base(url)
        if hp is None or not _local(hp[0]):
            continue
        if probe(*hp):
            out.append((name, url))
    return out


def offer_card(base_url: str, error_text: str, profiles: dict,
               ask, out, dispatcher) -> str | None:
    """The card. ask(prompt, options) -> str|None; out(line) prints;
    dispatcher(line) runs a slash command. Returns what was chosen
    ("start" | "switch" | "leave"), or None when no card was due —
    including when a fresh probe shows the server ANSWERING again (the
    error is stale; say nothing, the next turn just works)."""
    info = classify(base_url)
    if info is None or not is_dead_connect(error_text):
        return None
    host, port = info["host"], info["port"]
    if probe(host, port):
        return None

    label = info["label"] or "a local model server"
    out(f"nothing is listening at {host}:{port} ({label})")

    choice = ask("what now?", ["start it", "pick a live model", "leave it"])
    if choice in ("2", "pick a live model"):
        alts = alive_alternates(base_url, profiles)
        if not alts:
            hint = info["start"] or "start the server"
            out(f"no other setup is alive right now — run: {hint}")
            return "switch"
        lines = ", ".join(n for n, _ in alts)
        out("live now: " + lines)
        pick = ask(f"which one? ({lines})",
                   [n for n, _ in alts] + ["never mind"])
        if pick is not None and pick.isdigit() and int(pick) < len(alts):
            name = alts[int(pick)][0]
            dispatcher(f"/profile {name}")
            return "switch"
        return "leave"
    if choice in ("1", "start it"):
        hint = info["start"] or "start the server"
        out(f"run: {hint}   — then send your message again")
        return "start"
    return "leave"


def maybe_card(base_url: str, error_text: str, profiles: dict,
               dispatcher) -> None:
    """REPL entry point: the card if (and only if) the failure is a dead
    local port. Failures inside the card never touch the chat."""
    try:
        from .ui import info, muted

        def ask(prompt: str, options: list) -> str | None:
            print(muted(prompt))
            for i, o in enumerate(options):
                print(muted(f"  {i}. {o}"))
            try:
                return input(muted("> ")).strip()
            except (EOFError, KeyboardInterrupt):
                return None

        offer_card(base_url, error_text, profiles,
                   ask=ask, out=info, dispatcher=dispatcher)
    except Exception:                              # noqa: BLE001
        pass                                       # A card must never raise
