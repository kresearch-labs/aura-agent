"""console.py

Aura's chat presentation, designed for a security operator's console. REV-2
IDENTITY (user correction: the first pass borrowed Ψ/◈/❯ from the reference TUI
— Aura's mark is its receipt VOCABULARY, not a logo):

  answer_card(text, state, checks, target, elapsed)
      State-word card: the header IS the receipt status
      (PROVEN / PARTIAL / FAILED / BLOCKED), the footer is the
      evidence line (checks · target · time). A lab result card,
      not a chat bubble.

  activity(detail, ms, blast, outcome)
      Outcome ladder: dot-leader line, glyph = OUTCOME
      (ok ✓ / scope ⊘ / run ·), duration right-aligned.

  scope_block(target, why) blocked call as a first-class scope event
  status_bar(...) bracket-segmented operator strip
  prompt_line(eng, proven) [aura · engagement · N proven] — the
                             engagement envelope as the prompt.

Conhost hard rules: no emoji, no logo glyphs; ASCII fallback
(set_unicode(False), auto-detected by callers).
"""
from __future__ import annotations

from .ui import paint, C, plainlen as _plainlen

# unicode switch (callers may force ASCII for non-UTF-8 consoles)
_UNICODE = True


def set_unicode(on: bool) -> None:
    global _UNICODE
    _UNICODE = bool(on)


def unicode_ok() -> bool:
    return _UNICODE


def plainlen(s: str) -> int:
    """Visible width of s (ANSI-free). Re-exported from ui for callers."""
    return _plainlen(s)


# --------------------------------------------------------------- glyphs
_GLYPHS = {
    # key: (unicode, ascii)
    "card_tl": ("┌", "+"),
    "card_h": ("─", "-"),
    "card_bl": ("└", "+"),
    "ladder": ("├", "|"),
    "ladder_end": ("└", "|"),
    "scope": ("⊘", "x"),
    "ok": ("✓", "+"),
}


def _g(key: str) -> str:
    u, a = _GLYPHS[key]
    return u if _UNICODE else a


# receipt status → header word + color key. THE identity: the five-status
# vocabulary from receipts.py rendered as the card title.
_STATE_WORD = {
    "ok": ("PROVEN", "ok"),
    "warn": ("PARTIAL", "warn"),
    "fail": ("FAILED", "err"),
    "blocked": ("BLOCKED", "err"),
}


def _wrap(text: str, width: int) -> list[str]:
    out: list[str] = []
    for para in text.split("\n"):
        if not para.strip():
            out.append("")
            continue
        line = ""
        for word in para.split(" "):
            cand = f"{line} {word}".strip()
            if plainlen(cand) > width and line:
                out.append(line)
                line = word
            else:
                line = cand
        out.append(line)
    return out


def fmt_dur(ms: float | int) -> str:
    """Per-call duration: <60s → '0.4s'; >=60s → '1m02s'."""
    s = float(ms) / 1000.0
    if s < 60:
        return f"{s:.1f}s"
    return f"{int(s) // 60}m{int(s) % 60:02d}s"


def answer_card(text: str, state: str = "ok",
                width: int | None = None,
                checks: tuple[int, int] | None = None,
                target: str = "", elapsed: str = "",
                unicode_ok: bool | None = None) -> str:
    """State-word card: `┌─ PROVEN ──…` header, evidence footer."""
    if width is None:
        import shutil as _sh
        width = max(_sh.get_terminal_size().columns, 20)
    global _UNICODE
    saved = _UNICODE
    if unicode_ok is not None:
        _UNICODE = bool(unicode_ok)
    try:
        word, colkey = _STATE_WORD.get(state, _STATE_WORD["ok"])
        col = C.get(colkey, C.get("ok", 120))
        rule = C.get("rule", 247)
        tl, bl, h = _g("card_tl"), _g("card_bl"), _g("card_h")
        inner = max(width - 4, 20)
        head_txt = f"{tl}{h} {word} "
        head_fill = max(width - plainlen(head_txt) - 1, 3)
        top = paint(head_txt, col) + paint(h * head_fill, col)
        body: list[str] = [top]
        for ln in _wrap(text, inner):
            body.append(paint(f"{h} ", rule) + ln)
        foot_parts = []
        if checks:
            foot_parts.append(f"{checks[0]}/{checks[1]} checks")
        if target:
            foot_parts.append(target[:32])
        if elapsed:
            foot_parts.append(elapsed)
        if foot_parts:
            foot = f"{bl}{h} " + " · ".join(foot_parts) + " "
            body.append(paint(foot, col) +
                        paint(h * max(width - plainlen(foot) - 1, 3), col))
        else:
            body.append(paint(bl + h * (width - 2), col))
        return "\n".join(body)
    finally:
        _UNICODE = saved


def activity(detail: str, duration_ms: float | int = 0,
             blast: str = "read", outcome: str = "run",
             last: bool = False) -> str:
    """One outcome-ladder line: ├ branch, dot-leader to the duration,
    outcome glyph at the right. blast colors the detail text
    (read=dim / execute=bright / write=green)."""
    branch = paint(_g("ladder_end") if last else _g("ladder"),
                   C.get("rule", 247))
    dcol = {"read": C.get("label", 250),
            "execute": C.get("agent_text", 255),
            "write": C.get("ok", 120)}.get(blast, C.get("label", 250))
    detail = detail if len(detail) <= 40 else detail[:37] + "…"
    line = f"  {branch} {paint(detail, dcol)}"
    dur = fmt_dur(duration_ms) if duration_ms else ""
    if dur:
        pad = max(2, 44 - plainlen(detail) - len(dur))
        line += paint(" " * pad + "... " + dur, C.get("label", 250))
    oc = {"ok": ("✓", C.get("ok", 120)),
          "scope": ("⊘", C.get("err", 210)),
          "blocked": ("⊘", C.get("err", 210)),
          "refused": ("⊘", C.get("warn", 215)),
          "run": ("", 0)}.get(outcome, ("", 0))
    if oc[0]:
        line += "  " + paint(oc[0], oc[1])
    return line


def scope_block(target: str, why: str) -> str:
    """A blocked call as a first-class scope event — teaches scope
    in-line instead of a bare warning."""
    g = paint(_g("scope"), C.get("err", 210))
    return f"  {g} {target}: outside scope — {why}"


def divider(width: int | None = None) -> str:
    if width is None:
        import shutil as _sh
        width = max(_sh.get_terminal_size().columns, 20)
    return paint(_g("card_h") * width, C.get("rule", 247))


def ctx_role(pct_used: int, fire_pct: float | None = None) -> str:
    """The color tier for a context meter, keyed to the point where the chat
    actually rolls/compacts (the gauge must measure against the thing that
    fires, not a fixed half of the window). green < 60% of the way
    to the fire line; amber 60–100%; red at/after. Without a known fire point:
    the legacy 60/85 tiers of the window.
    """
    if fire_pct and fire_pct > 0:
        r = pct_used / fire_pct
        return "ok" if r < 0.6 else "warn" if r < 1.0 else "err"
    return "ok" if pct_used < 60 else "warn" if pct_used < 85 else "err"


def context_breakdown(gov, messages: list, schema_tools_sent: int = 0,
                      schema_tools_all: int = 0) -> dict:
    """The anatomy of the next call, block by block — /context's numbers.
    Derived from the same objects that assemble the call, so the rows sum
    to the governor's own total (no orphan tokens, CC #45719's lesson)."""
    system = [m for m in messages if m.get("role") == "system"]
    talk = [m for m in messages if m.get("role") != "system"]
    schema_chars = int(getattr(gov, "schema_chars", 0) or 0)

    def est(g, m):
        # est_tokens_msg counts tokens already — convert back to chars so
        # every block passes through the same chars→tokens gate below.
        return int(g.est_tokens_msg(m) * g._cpt())

    sys_chars = sum(est(gov, m) for m in system)
    hist_chars = sum(est(gov, m) for m in talk)
    cpt = gov._cpt()

    def blk(name, chars, note=""):
        tok = int(chars / cpt)
        return {"block": name, "tokens": tok,
                "pct": round(100 * tok / gov.ctx, 1) if gov.ctx else 0,
                "note": note}

    fire = gov.fire_pct()
    used = gov.count(messages)
    rows = [
        blk("system prompt", sys_chars),
        blk("tool schemas", schema_chars,
            f"{schema_tools_sent} of {schema_tools_all} tools sent"
            if schema_tools_all else ""),
        blk("conversation history", hist_chars),
    ]

    # B.20's six native categories, measured through this same governor.  The
    # legacy three rows above stay byte-for-byte compatible with `/context`;
    # Desktop consumes `categories` rather than maintaining its own arithmetic.
    from .notes import is_note
    names = ("system", "rules", "memory", "tools", "messages", "outputs")
    category_chars = {name: 0 for name in names}
    system_seen = False
    memory_markers = (
        "[MEMORY", "[AGENT JOURNAL", "[PAST CHATS", "[WHAT IS TRUE NOW",
        "[YOUR MESSAGES", "[TASK STATE", "[COMPACTED",
    )
    for message in messages:
        role = str(message.get("role") or "")
        text = str(message.get("content") or "").lstrip()
        if role == "tool":
            category = "outputs"
        elif role == "system":
            is_memory = any(marker in text for marker in memory_markers)
            if is_memory:
                category = "memory"
            elif not system_seen:
                category = "system"
                system_seen = True
            else:
                category = "rules"
        elif is_note(message):
            category = "memory"
        else:
            category = "messages"
        category_chars[category] += est(gov, message)
    category_chars["tools"] = schema_chars
    categories = []
    for name in names:
        note = (f"{schema_tools_sent} of {schema_tools_all} tools sent"
                if name == "tools" and schema_tools_all else "")
        row = blk(name, category_chars[name], note)
        row["category"] = row.pop("block")
        row["chars"] = category_chars[name]
        categories.append(row)

    free_at = max(0, gov.ctx - used - int(getattr(gov, "reply_reserve", 0)))
    out = {
        "used": used, "window": gov.ctx,
        "pct": round(100 * used / gov.ctx, 1) if gov.ctx else 0,
        "fire_pct": fire,
        "fire_tokens": int(gov.ctx * fire / 100) if fire else None,
        "reply_reserve": int(getattr(gov, "reply_reserve", 0) or 0),
        "free": free_at, "rows": rows, "categories": categories,
    }
    return out


def render_context_breakdown(b: dict) -> list:
    """Plain lines for the chat — every row actionable, history included, the fire
    line drawn (CC's law).
    """
    def kt(n: int) -> str:
        return f"{n:,}"

    out = [f"context: {kt(b['used'])} / {kt(b['window'])} tok "
           f"({b['pct']}% of the window)"]
    for r in b["rows"]:
        if not r["tokens"]:
            continue
        out.append(f"  {r['block']:<22}{kt(r['tokens']):>10} tok  {r['pct']:>5}%"
                   + (f"  ({r['note']})" if r["note"] else ""))
    if b["fire_tokens"]:
        room = b["fire_tokens"] - b["used"]
        if room > 0:
            out.append(f"  ├ Aura summarizes older messages at "
                       f"{kt(b['fire_tokens'])} tok — about {kt(room)} tok of "
                       "workroom left")
        else:
            out.append("  ├ at/past the summarize line — older messages "
                       "leave the view next call")
    if b["reply_reserve"]:
        out.append(f"  ├ reply reserve: {kt(b['reply_reserve'])} tok "
                   "(kept for the model's answer)")
    out.append(f"  └ free after all that: about {kt(max(0, b['free']))} tok")
    return out


def status_bar(model: str = "", ctx_pct: int | None = None,
               elapsed: str = "", proven: int | None = None,
               target: str = "", tokens: str = "",
               ctx_total: int = 0, ctx_used: int | None = None,
               fire_pct: float | None = None) -> str:
    """Bracket-segmented operator strip, no leading glyph: [model | ctx 3k/131k
    tok · NN% ▰▰▱▱ | elapsed | tokens] Absolute numbers are the law. ctx_used
    is the real measured count — shown verbatim; the percentage is derived from
    it, never the other way round.
    """
    segs: list[str] = []
    if model:
        segs.append(model)
    if ctx_pct is not None or (ctx_used is not None and ctx_total):
        bar_w = 10
        if ctx_pct is None and ctx_total:
            ctx_pct = int(100 * (ctx_used or 0) / ctx_total)
        ctx_pct = ctx_pct or 0
        fill = max(0, min(bar_w, bar_w * ctx_pct // 100))
        col = C.get(ctx_role(ctx_pct, fire_pct), 120)
        # ▰▱ meter
        bar = paint("▰" * fill + "▱" * (bar_w - fill), col)
        if ctx_total:
            def _ktok(n: int) -> str:
                return f"{n // 1000}k" if n >= 1000 else str(n)
            shown_used = _ktok(ctx_used if ctx_used is not None
                               else int(ctx_total * ctx_pct / 100))
            segs.append(f"ctx {shown_used}/"
                        f"{_ktok(ctx_total)} tok · {ctx_pct}% {bar}")
        else:
            segs.append(f"ctx {ctx_pct}% {bar}")
    if elapsed:
        segs.append(elapsed)
    if tokens:
        segs.append(tokens)
    # "N proven" + cwd target segments dropped
    if not segs:
        return ""
    return (paint("┃", C.get("rule", 110))
            + paint("[", C.get("rule", 110))
            + paint(" | ", C.get("rule", 247)).join(segs)
            + paint("]", C.get("rule", 110))
            + paint("┃", C.get("rule", 110)))


def prompt_line(engagement: str, proven: int = 0) -> str:
    """The engagement envelope as the prompt — no glyph: ►"""
    return paint("►", C.get("agent_marker", 87)) + " "
