"""side_question.py — /btw: a quick question beside the work. The model sees the
chat so far and gives one answer; it uses no tools, nothing is added to the chat,
and a running task goes on undisturbed."""
from __future__ import annotations

ASK = ("A quick side question from the person, while the work goes on. Answer it from what "
       "is already in this chat, shortly and in plain text. Call no tools, and don't go on "
       "with the task here. If the chat doesn't hold the answer, say so.\n\n")


def _seen(loop, session) -> tuple[list[dict], list | None]:
    """The chat as the model last saw it (a running task's steps too), and its
    tool list — kept the same so a server that caches re-reads it cheaply."""
    messages = list(session.messages)
    sent = getattr(loop, "_last_sent", None)
    if sent and getattr(loop, "_session_ref", None) is session:
        send, tools = list(sent[0]), sent[1]
        last = messages[-1] if messages else {}
        # The finished answer came after that call
        if last.get("role") == "assistant" and last.get("content") and not last.get("tool_calls"):
            send.append(last)
        return send, tools
    while messages and messages[-1].get("tool_calls"):   # A call without its result yet
        messages.pop()
    return messages, None


def answer(loop, session, question: str, cancel=None) -> str:
    """The answer in plain text; "" when it was stopped."""
    from .habit_line import strip_lines
    from .llm import LLMClient
    from .notes import aura_note
    from .usage_stats import add_native_usage
    send, tools = _seen(loop, session)
    ask = send + [{"role": "user", "content": aura_note(ASK + question)}]
    key = str(getattr(session, "path", "") or "")
    if getattr(loop, "_usage_session", None) != key:      # Reopened, nothing sent yet:
        loop.chat_usage = session.native_usage()          # The total starts from the saved one
        loop._usage_session = key
    llm = LLMClient(loop.llm.p)           # Its own client: the task's call isn't touched
    llm.cancel_event = cancel
    res = None
    for offered in ([tools, None] if tools else [None]):
        res = llm.chat(ask, tools=offered, side=True)
        add_native_usage(loop.chat_usage, res.usage)
        if cancel is not None and cancel.is_set():
            return ""
        if (res.content or "").strip():
            return strip_lines(res.content).strip()
    raise RuntimeError("the model gave no answer")
