"""everyday.py — Aura's own skills for everyday work, used without asking.

skill_pick.py offers skills for BIG work and asks first. A letter, a budget
or a CV is small work, so it never got one. These few ship with Aura, are
short, and hold rules only (never a sample to copy); when a request clearly
asks for one of them it is sent once, and one line says so.

  - matched on the person's words, no model call: what is asked for ("write
    … letter"), not a word that only appears somewhere;
  - never for work on code;
  - one per request; not sent again while the chat still shows it;
  - the person's own skill with the same name is used instead;
  - off with /skills everyday off (options: skills.everyday).
"""
from __future__ import annotations

import re

MARK = "[SKILL FOR THIS WORK: "

# Work on code, or on a program that handles letters, budgets …
_CODE = re.compile(
    r"\b(functions?|class(?:es)?(?! \d)|methods?|modules?|repo(?:sitory)?|codebase|source code|code|api|endpoints?|"
    r"unit ?tests?|pytest|tests? (?:for|fail\w*|pass\w*)|failing|bugs?|stack ?trace|traceback|exception|regex|"
    r"refactor\w*|implement\w*|debug\w*|compil\w+|deploy\w*|commit|pull request|merge|branch|script|css|html|"
    r"javascript|typescript|python|react|svelte|django|flask|node|sql|database|schema|component|parser|"
    r"web ?(?:site|page|app)|(?:landing|home|log-?in) ?page|app|frontend|backend|docker\w*|kubernetes|config(?:uration)?|json|yaml|cli|"
    r"readme(?=\.md)|variable|imports?|rust|golang|program|animations?|(?:build|dist|src|logs?|cache|test) (?:folder|director(?:y|ies)|files?))\b"
    r"|\w\.(?:py|js|ts|tsx|jsx|go|rs|java|c|cpp|h|rb|php|sh|ps1|sql|css|html|json|ya?ml|toml|svelte|vue)\b", re.I)
# A folder of files is called many things; these words are fine there
_CODE_OK = re.compile(r"\b(?:setup|install)\.\w+", re.I)

_DO = (r"(?:write|draft|make|create|do|prepare|needs?|wants?|track|build|give|help|update|improve|fix|redo|put|turn|generate|"
       r"design|clean|rewrite|escrib\w+|haz\w*|crea\w*|redact\w+|necesito|quiero|schreib\w*|mach\w*|erstell\w*|"
       r"brauche|[ée]cri\w*|r[ée]dig\w+|fai\w*|cr[ée]e\w*|scriv\w*|crea\w*|escrev\w*|fa[çz]\w*|preciso)")
_NEAR = r"(?:[^.!?\n]|\.(?=\w)){0,80}?"        # The same sentence; "notes.md" doesn't end it


def _asks(what: str) -> re.Pattern:
    return re.compile(rf"\b{_DO}\b{_NEAR}\b(?:{what})\b", re.I)


# In order: the first that matches is used
_WHEN: tuple[tuple[str, tuple[re.Pattern, ...]], ...] = (
    ("cv", (
        _asks(r"cv|c\.v\.|r[ée]sum[ée](?! of)|curriculum(?: vitae)?|curr[íi]culum|lebenslauf|my resume"),
        re.compile(r"\b(?:my|a|old|new)[ _](?:cv|r[ée]sum[ée])\b|\bcv\.\w{3,4}\b|\bmi curr[íi]culum\b", re.I))),
    ("presentation", (
        _asks(r"presentation|power ?point|pptx?|slides?|slide ?(?:show|deck)|presentaci[óo]n|diapositivas|"
              r"pr[äa]sentation|folien|pr[ée]sentation|diapos\w*|presentazione|apresenta[çc][ãa]o"),)),
    ("formal-letter", (
        _asks(r"(?<!news )letters?(?!-)(?! (?:of the alphabet|by letter|case|count\w*))|carta|(?:\w*brief)(?!ing)|"
              r"k[üu]ndigung|lettre|courrier|lettera"),
        re.compile(rf"\b(?:cover letter|letter (?:to|for))\b{_NEAR}\b(?:write|draft)\b"
                   rf"|\b(?:brief|k[üu]ndigung)\b{_NEAR}\bschreib\w*", re.I),
        re.compile(r"\bwrite to (?:my|the|our)\b(?!.{0,40}\b(?:file|disk|log|folder)\b)", re.I))),
    ("tidy-files", (
        re.compile(rf"\b(?:sort|tidy|organi[sz]e|clean ?up|order|arrange|declutter|file away|orden\w+|"
                   rf"organiz\w+|sortier\w*|aufr[äa]um\w*|r[äa]um\w*|range\w*|trie\w*)\b{_NEAR}\b(?:files|folders?|"
                   r"downloads?|desktop|photos?|pictures?|papers|documents|director(?:y|ies)|archivos|carpetas?|"
                   r"fotos|dateien|ordner|bilder|fichiers|dossiers?)\b(?! (?:by|in) (?:the )?(?:table|list))", re.I),
        re.compile(rf"\bput\b{_NEAR}\b(?:files|photos|pictures|papers|documents)\b{_NEAR}\b(?:in order|"
                   r"(?:in|into) (?:\w+ )?folders?)\b", re.I),
        re.compile(rf"\b(?:folder|downloads|desktop)\b{_NEAR}\b(?:mess|chaos|messy)\b"
                   rf"|\b(?:clean ?up|tidy)\b{_NEAR}\b(?:doubles|duplicates)\b", re.I))),
    ("trip-plan", (
        re.compile(rf"\bplan\w*\b{_NEAR}\b(?:trip|holidays?|vacation|city break|journey|weekend|honeymoon|"
                   r"\d+[- ]days? (?:in|to)|days? (?:in|trip)|viaje|reise|urlaub|voyage|viaggio|viagem)\b", re.I),
        re.compile(rf"\bwhat (?:can|should|could) (?:we|i) (?:do|see|visit)\b{_NEAR}\bin\b{_NEAR}\b(?:days?|hours|"
                   r"weekend|kids|baby)\b", re.I),
        re.compile(r"\b(?:itinerary|travel plan|reiseplan|itinerario)\b", re.I),
        re.compile(rf"\b(?:one day|a day|\d+ days?|weekend|\d+ hours)\b{_NEAR}\b(?:in|at|to|between flights)\b"
                   rf"(?:.|\n){{0,200}}?\b(?:what (?:should|can|could) (?:we|i)|plan|see something|visit)\b", re.I))),
    ("meeting-notes", (
        re.compile(r"\b(?:meeting|call|minutes|parents'? evening|stand-?up|besprechung|sitzung|reuni[óo]n|"
                   r"r[ée]union|riunione|treffen)\w*\b(?:.|\n){0,120}?\b(?:summar\w+|notes?|minutes|recap|"
                   r"action (?:items|points)|came out|decided|protokoll|resum\w+|acta|compte[- ]rendu)\b", re.I),
        re.compile(rf"\b(?:summar\w+|minutes|recap|clean ?up|write up|tidy|protokoll|resum\w+|acta|what came out)\b"
                   rf"(?:.|\n){{0,80}}?\b(?:meeting|call|minutes|talk|discussion|my notes|besprechung|sitzung|"
                   r"reuni[óo]n|r[ée]union|stand-?up)\b", re.I),
        _asks(r"minutes(?! (?:of|per|a day|each|long))|protokoll|meeting notes"))),
    ("compare-offers", (
        re.compile(rf"\b(?:compare|comparing|which|best|better|cheaper|cheapest|choose|decide|vergleich\w*|"
                   rf"compar\w+|welche\w*)\b{_NEAR}\b(?:offers?|quotes?|quotations?|deals?|plans?|contracts?|tariffs?|"
                   r"jobs?|painters?|plumbers?|insurances?|angebot\w*|ofertas?|offres?|devis|offerte)\b", re.I),
        re.compile(r"\b(?:offers?|quotes?|angebote|ofertas?)\b(?:.|\n){0,120}?\b(?:compare|which|best|better|cheapest)\b", re.I),
        re.compile(r"\b(?:lease or buy|buy or (?:lease|rent)|rent or buy)\b|\b(?:what|which) is (?:the )?cheap(?:er|est)\b",
                   re.I))),
    ("budget", (
        _asks(r"budget|presupuesto|haushalts\w*|bilancio|or[çc]amento|expenses|spending|income|savings"),
        re.compile(rf"\b(?:excel|spreadsheet|xlsx)\b(?:.|\n){{0,200}}?\b(?:budget|costs?|money|earn|save|rent|paid|"
                   r"owes?|income|expenses|spent)\b", re.I),
        re.compile(rf"\b(?:costs?|money|earn|save|rent|paid|owes?|income|expenses|spent|bank)\b(?:.|\n){{0,200}}?"
                   r"\b(?:excel|spreadsheet|xlsx)\b", re.I),
        re.compile(r"\b(?:who owes whom|where my money (?:went|goes))\b", re.I))),
)
NAMES = frozenset(n for n, _ in _WHEN)


def on() -> bool:
    try:
        from .options import get
        return bool(get("skills.everyday"))
    except Exception:                                # noqa: BLE001
        return False


def match(text: str) -> str | None:
    """The one everyday skill this request clearly asks for, or None."""
    t = str(text or "")[:2000]
    if not t.strip() or _CODE.search(_CODE_OK.sub(" ", t)):
        return None
    for name, pats in _WHEN:
        if any(p.search(t) for p in pats):
            return name
    return None


def block(name: str, skill: dict) -> str:
    from .skill_pick import BODY_MAX
    return (f"{MARK}{name} — follow it where it fits; what the person asks for always comes "
            f"first]\n{str(skill.get('body', ''))[:BODY_MAX]}")


def for_task(root, task: str, shown: list[dict]) -> tuple[str, str] | None:
    """(name, the text to send) for this request; None when nothing fits or
    the chat still shows it."""
    if not on():
        return None
    name = match(task)
    if not name:
        return None
    from .skills import load_skills
    skill = load_skills(root).get(name)
    if not skill or not skill.get("body"):
        return None
    text = block(name, skill)
    if any(m.get("role") == "system" and str(m.get("content") or "") == text for m in shown):
        return None
    return name, text
