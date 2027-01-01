"""ask_card.py — every permission question, written once.

The desktop, the terminal, the phone and an editor only draw what is made
here, so the words and the choices can't differ between them:

  title   the question ("Save files in Pictures?")
  about   one line: what will happen
  exact   the real command or file, never the model's own words for it
  choices what can be answered; each says what it does, never just "Yes"

A choice has an id the engine acts on: `once`, `chat`, `always` allow (for that
long), `other` names another folder, `copy` saves a copy first, `box` gets the
sandbox; `deny` and any choice with `say` don't allow anything — `say` is what
Aura is told to do instead.
"""
from __future__ import annotations

import re

ALLOWS = ("once", "chat", "always", "copy", "box")
MAX_EXACT = 20_000


def choice(id: str, label: str, tone: str = "", say: str = "") -> dict:
    """tone: "main" (what Enter picks), "danger" (can't be undone) or ""."""
    return {"id": id, "label": label, **({"tone": tone} if tone else {}), **({"say": say} if say else {})}


def card(title: str, about: str, choices: list[dict], exact: str = "") -> dict:
    return {"title": title, "about": about, "exact": exact, "choices": choices}


# ------------------------------------------------------------ the kinds --
_VERBS = (("push", "Push"), ("publish", "Publish"), ("deploy", "Deploy"), ("--prod", "Deploy"),
          ("upload", "Upload"), ("release", "Release"), ("mail", "Send"))


def send(what: str, where: str = "") -> dict:
    low = what.lower()
    word = next((v for k, v in _VERBS if k in low), "Send")
    title = f"{word} this?" if word != "Send" else "Send this out of your computer?"
    return card(title, (f"The script {where} runs: {what}. " if where else "")
                + "It leaves your computer, so it can't be taken back.",
                [choice("once", word if word != "Send" else "Send it", "main"),
                 choice("show", "Show me what goes out first",
                        say="Don't run it yet. First show the user, in short, exactly what would go out. "
                            "Then run this same command again: they are asked again"),
                 choice("deny", f"Don't {word.lower()}")])


def wipe(what: str, where: str = "") -> dict:
    return card("Wipe this for good?", (f"The script {where} runs: {what}. " if where else "")
                + "No saved copy brings it back.",
                [choice("deny", "Keep it", "main"), choice("once", "Wipe it for good", "danger")])


def delete(why: str) -> dict:
    return card("Run this without a saved copy?", f"{why[:1].upper()}{why[1:]}.",
                [choice("deny", "Don't run it", "main"),
                 choice("copy", "Save a copy first, then run it"),
                 choice("once", "Run it without a copy", "danger")])


def reaches(what: str, where: str = "") -> dict:
    return card("Change something outside this project?",
                (f"The script {where} runs: {what}. " if where else "")
                + "It reaches outside the project, or can't be undone.",
                [choice("once", "Run it", "main"), choice("deny", "Don't run it")])


def outside_code(what: str, where: str = "") -> dict:
    inst = what.startswith("installs ")
    return card(f"Install {what[9:]}?" if inst else "Run a program from the internet?",
                (f"The script {where} does this. " if where else "")
                + ("It comes from the internet and runs on your computer."
                   if inst else f"It {what}."),
                [choice("once", "Install" if inst else "Run it", "main"),
                 choice("without", "Find a way without it",
                        say="Do it without this: use what is already here"),
                 choice("deny", "Don't install" if inst else "Don't run it")])


def closes(what: str) -> dict:
    return card(f"Close {what}?", f"Every open {what} on your computer closes. Unsaved work in it can be lost.",
                [choice("once", "Close it", "main"), choice("chat", "Close it, and don't ask again in this chat"),
                 choice("deny", "Leave it open")])


def unseen(why: str, where: str, box: bool) -> dict:
    it = where or "this command"
    return card(f"Run {it}?", f"Aura can't tell beforehand what it changes: {why}.",
                [choice("chat", "Run it, for this chat", "main"), choice("once", "Just this once"),
                 *([choice("box", "Set up the sandbox, then run it there")] if box else []),
                 choice("deny", "Don't run it")])


def no_box(fix: str, can_get: bool, strict: bool) -> dict:
    """A sandbox was asked for and this computer has none."""
    return card("There's no sandbox on this computer", "You asked for this to run in one. " + fix,
                [*([choice("box", "Set one up, then run it there", "main")] if can_get else []),
                 *([] if strict else [choice("once", "Run it normally, just this once"),
                                      choice("chat", "Run everything normally, for this chat")]),
                 choice("deny", "Cancel")])


def network() -> dict:
    return card("Give this full internet access?",
                "Aura's list of websites doesn't apply to it then.",
                [choice("chat", "Allow for this chat", "main"), choice("once", "Just this once"),
                 choice("deny", "Don't allow")])


def folder(path, where, wide: bool, writes_file: bool, always: bool) -> dict:
    """Outside the project. wide: a whole drive or the home folder, never
    allowed as a whole."""
    name = getattr(where, "name", "") or str(where)
    if wide:
        return card("Use this place outside your project?",
                    f"{where} is too wide to allow as a whole, so this covers only what is shown.",
                    [*([choice("chat", "Allow this file for this chat", "main"),
                        choice("once", "Just this once")] if writes_file else
                       [choice("once", "Just this once", "main")]),
                     choice("other", "Use another folder…"), choice("deny", "Don't allow")])
    return card(f"{'Save files in' if writes_file else 'Work in'} {name}?",
                f"{where} is outside your project.",
                [choice("chat", "Allow for this chat", "main"), choice("once", "Just this once"),
                 *([choice("always", "Always in this project")] if always else []),
                 choice("other", "Use another folder…"), choice("deny", "Don't allow")])


def first_folder(where) -> dict:
    return card("Where should this work live?", "No project is open, so Aura makes a folder for it.",
                [choice("chat", f"Use {where}", "main"), choice("other", "Use another folder…"),
                 choice("deny", "Don't write it")])


def site(host: str) -> dict:
    return card(f"Open {host}?", "It isn't on this project's list of websites.",
                [choice("chat", "Allow for this chat", "main"), choice("always", "Always in this project"),
                 choice("deny", "Don't open it")])


def key(name: str) -> dict:
    return card(f"Let it use {name}?", "It's a key saved on this computer. Commands don't see it unless you say so.",
                [choice("chat", "Allow for this chat", "main"), choice("once", "Just this once"),
                 choice("always", "Always in this project"), choice("deny", "Run it without the key")])


def leave_box(reason: str) -> dict:
    return card("Run this outside the sandbox?", f"The sandbox blocked it: {reason}",
                [choice("once", "Run it outside, just this once", "main"),
                 choice("chat", "Run everything outside, for this chat"),
                 choice("deny", "Don't run it")])


def plain(title: str, about: str, yes: str, no: str, always: str = "") -> dict:
    return card(title, about, [choice("once", yes, "main"), *([choice("always", always)] if always else []),
                               choice("deny", no)])


_NAMED = {"cronjob": ("Save this schedule?", "Save it", "Don't save it"),
          "delegate": ("Start this subagent?", "Start it", "Don't start it"),
          "browser_run": ("Do this on the website?", "Do it", "Don't do it"),
          "settings_set": ("Change this setting?", "Change it", "Keep it as it is"),
          "skill_write": ("Save this skill?", "Save it", "Don't save it"),
          "rules_add": ("Add this rule?", "Add it", "Don't add it"),
          "rules_remove": ("Remove this rule?", "Remove it", "Keep it"),
          "memory_write": ("Remember this?", "Remember it", "Don't remember it"),
          "write_file": ("Change this file?", "Change it", "Don't change it"),
          "edit_file": ("Change this file?", "Change it", "Don't change it"),
          "run_command": ("Run this command?", "Run it", "Don't run it"),
          "process_start": ("Start this program?", "Start it", "Don't start it"),
          "run_code": ("Run this code?", "Run it", "Don't run it")}


def generic(tool: str, heading: str | None, why: str, can_always: bool) -> dict:
    """For any call without a card of its own, a new or unknown one too: its
    name and the reason, never a guess."""
    title, yes, no = _NAMED.get(tool, ("", "", ""))
    if not title:
        title = (heading if heading and not heading.startswith("needs your OK") else
                 "Let Aura use " + re.sub(r"^mcp__([^_]+(?:_[^_]+)*)__", r"\1: ", tool).replace("_", " "))
        title = title[:1].upper() + title[1:]
        title, yes, no = title if title.endswith("?") else title + "?", "Allow once", "Don't allow"
    return plain(title, (why[:1].upper() + why[1:]) if why else "", yes, no,
                 "Always, for exactly this" if can_always else "")


# ----------------------------------------------------- what is answered --
class Note(str):
    """The note a decision leaves, with the choice that was picked."""
    picked = ""

    def __new__(cls, text: str, picked: str = ""):
        s = super().__new__(cls, text)
        s.picked = picked
        return s


def with_other_ways(c: dict, ways) -> dict:
    """The model's own suggestions for this situation, as choices. They allow
    nothing: picking one is a no that says what to do instead."""
    out = []
    for i, w in enumerate(ways if isinstance(ways, (list, tuple)) else []):
        text = " ".join(str(w).split())[:80]
        if text and len(out) < 2:
            out.append(choice(f"way{i + 1}", "Instead: " + text, say=text))
    if not out:
        return c
    at = next((i for i, x in enumerate(c["choices"]) if x["id"] == "deny" and x.get("tone") != "main"),
              len(c["choices"]))
    return {**c, "choices": [*c["choices"][:at], *out, *c["choices"][at:]]}


def settle(answer: str, c: dict) -> tuple[str, str]:
    """(choice id, what to do instead) for an answer from any screen. An answer
    this card doesn't offer is a no — except a plain yes from a screen that
    only knows yes: the shortest yes there is."""
    by = {x["id"]: x for x in c["choices"]}
    a = str(answer or "").strip()
    if a.startswith("redirect:"):
        return (a, "") if "other" in by else ("deny", "")
    if a not in by:
        if a in ("once", "chat", "always"):
            a = next((x for x in ("once", "chat") if x in by), "deny")
        else:
            a = "deny"
    if a == "other":                       # No folder came with it
        return "deny", ""
    return a, str(by.get(a, {}).get("say") or "")


def label_of(id: str, c: dict) -> str:
    return next((x["label"] for x in c["choices"] if x["id"] == id), "")
