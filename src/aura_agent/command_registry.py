"""command_registry.py — the single source of truth for slash commands.

One table feeds help, the `/` picker, TAB completion, and startup hints. Every
entry: name, plain-English description (verb-first, no jargon), usage string, a
group (basics | project | model | session), optional aliases, and an optional
example.

Rules (plan): - descriptions say what YOU (the user) get — never internal
jargon - usage shows both bare and argument forms where both exist - bare form
= picker, never a syntax error - aliases resolve through get and completion
(/reset → new)
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CommandSpec:
    name: str          # "/model"
    desc: str          # "switch the AI model mid-chat — bare opens a picker"
    usage: str         # "usage: model [name] · bare = picker"
    group: str         # Basics | project | model | session
    example: str | None = None
    aliases: tuple[str, ...] = ()  # ("/reset")
    shortcut: str = ""     # Optional native key, shared with Desktop's palette


COMMANDS: list[CommandSpec] = [
    # --- basics -----------------------------------------------------------
    CommandSpec("/help", "show every command, grouped, with how to use it",
                "usage: /help", group="basics", example="try: /help"),
    CommandSpec("/app", "open Aura Desktop on this same profile",
                "usage: /app", group="basics"),
    CommandSpec("/status", "where things stand: mode, model, context, spend",
                "usage: /status", group="basics", example="try: /status"),
    CommandSpec("/context", "what fills the model's window: every block, the summarize line",
                "usage: /context", group="basics", example="try: /context"),
    CommandSpec("/new", "start a fresh session (current one stays on disk)",
                "usage: /new [name]  ·  /new now skips the confirm",
                group="basics", aliases=("/reset",), shortcut="Ctrl+N"),
    CommandSpec("/resume", "your chats, by id — open, search, delete (trash), restore, pin, "
                "archive, rename, export",
                "usage: /resume · /resume <#id|title|latest> · info|delete|restore|pin|unpin|"
                "archive|unarchive <#id> · rename <#id> <title> · export <#id> [md|jsonl] · "
                "search <words> · trash [empty] · archived · sort used|name|full|made",
                group="basics", aliases=("/sessions",)),
    CommandSpec("/delete", "delete a chat into the trash (= /resume delete; restorable)",
                "usage: /delete <#id>", group="basics"),
    CommandSpec("/retry", "re-send your last message to the agent",
                "usage: /retry", group="basics"),
    CommandSpec("/btw", "a quick question beside the work: one answer, not added to the chat",
                "usage: /btw <question>  ·  works while Aura works  ·  /btw stop",
                group="basics"),
    CommandSpec("/assist", "permissions: when Aura asks before it acts",
                "usage: /assist  ·  bare = menu  ·  /assist L1|L2|L3",
                group="basics"),
    CommandSpec("/mode", "switch BUILD (full tools) / PLAN (read-only)",
                "usage: /mode  ·  bare = menu  ·  /mode build|plan",
                group="basics"),
    CommandSpec("/kill", "stop a running task (Esc does the same)",
                "usage: /kill", group="basics", shortcut="Esc"),
    CommandSpec("/keys", "every keyboard shortcut",
                "usage: /keys  ·  or press ? in an empty box", group="basics", shortcut="?"),
    CommandSpec("/copy", "copy the last answer to the clipboard",
                "usage: /copy", group="basics"),
    CommandSpec("/display", "how much the chat shows: simple, detailed or everything; thinking on/off",
                "usage: /display simple|detailed|everything · /display thinking on|off",
                group="basics"),
    CommandSpec("/focus", "a quiet view: your message, the answer, one line per task (tool rows hidden)",
                "usage: /focus", group="basics", shortcut="Ctrl+."),
    CommandSpec("/findaway", "when something is missing, Aura offers to find a way (asks first) — on/off",
                "usage: /findaway · /findaway on|off", group="model"),
    CommandSpec("/hooks", "your hook scripts per event (tool start, tool done, compact) — list, turn on/off",
                "usage: /hooks · /hooks on|off <event> · events: tool_start, tool_done, compact",
                group="model"),
    CommandSpec("/machine", "the machine and what Aura holds; watch memory while working — on/off",
                "usage: /machine · /machine on|off", group="model"),
    CommandSpec("/think", "how hard the model thinks: auto, off, low, medium, high (this chat)",
                "usage: /think · /think off|low|medium|high|auto [permanent]", group="model"),
    CommandSpec("/sidebar", "the fullscreen sidebar: model, context, switches, plan, changed files (on/off)",
                "usage: /sidebar", group="basics"),
    CommandSpec("/tui", "the chat screen: inline (your terminal's scrollback) or fullscreen (the whole window)",
                "usage: /tui · /tui fullscreen|inline", group="basics"),
    CommandSpec("/vim", "vim keys in the input box (on/off, remembered)",
                "usage: /vim", group="basics"),
    CommandSpec("/statusline", "choose what the status line shows",
                "usage: /statusline [mode model context tokens project branch time | reset]",
                group="basics"),
    CommandSpec("/storage", "what Aura's own files take up — measured, nothing deleted",
                "usage: /storage · /storage sweep preview [days] · /storage sweep on|off|<days>",
                group="basics", example="try: /storage"),
    CommandSpec("/exit", "save a checkpoint and leave",
                "usage: /exit", group="basics", aliases=("/quit",)),
    # --- project ----------------------------------------------------------
    CommandSpec("/results", "results the agent recorded, and whether each is proven",
                "usage: /results [id]", group="project", aliases=("/findings",)),
    CommandSpec("/receipt", "show a run receipt: what ran, proof, tokens",
                "usage: /receipt [run-id | verify]  ·  bare = latest  ·  "
                "verify = check the receipt chain", group="project"),
    CommandSpec("/insights", "session analytics from the audit tape",
                "usage: /insights", group="project"),
    CommandSpec("/usage", "token ledger for this session",
                "usage: /usage", group="project"),
    CommandSpec("/mcp", "MCP servers: list, well-known ones, search, add (asks), remove, sign in",
                "usage: /mcp · /mcp popular · /mcp search <words> · /mcp add <name> · /mcp on|off <name>"
                " · /mcp remove <name>"
                " · /mcp login|logout <name> [paste]",
                group="project"),
    CommandSpec("/cron", "scheduled jobs: a card each (next run, last result); add, pause, resume, remove, run",
                "usage: /cron · /cron add <when> <task> · /cron pause|resume|remove|run <id>",
                group="project"),
    CommandSpec("/blueprint", "ready-made scheduled jobs — shown and confirmed before adding",
                "usage: /blueprint · /blueprint <name> field=value …", group="project"),
    CommandSpec("/transcript", "the whole chat so far, scrollable (tool calls and notes too)",
                "usage: /transcript", group="basics"),
    CommandSpec("/setup", "the setup board — every choice on one screen, each checked on this machine",
                "usage: /setup", group="basics"),
    CommandSpec("/image", "attach the clipboard's image (or a file) to your next message",
                "usage: /image · /image <file>", group="basics"),
    CommandSpec("/vault", "saved site logins (the model never sees them)",
                "usage: /vault · /vault remove <site> · adding: aura vault add <site> in a terminal",
                group="project"),
    CommandSpec("/research", "how far web research goes: basic · normal (default) · deep",
                "usage: /research · /research basic|normal|deep [permanent]", group="project"),
    CommandSpec("/settings", "Aura's options: list, find, set, reset, undo (alias /config)",
                "usage: /settings · /settings find WORDS · /settings KEY · "
                "/settings set KEY VALUE · /settings reset KEY · /settings undo",
                group="project"),
    CommandSpec("/web", "web search: connected services, open public sources, all-websites switch",
                "usage: /web · /web open on|off · /web all on|off",
                group="project"),
    CommandSpec("/add-dir", "folders outside the project Aura may also use",
                "usage: /add-dir  ·  /add-dir <folder> [permanent]  ·  /add-dir remove <folder>",
                group="project"),
    CommandSpec("/scope", "websites and hosts this project may reach",
                "usage: /scope  ·  /scope add example.com  ·  /scope remove <item>",
                group="project"),
    CommandSpec("/rules", "project constraints — add, remove, list what must hold",
                "usage: /rules  ·  /rules add <text>  ·  /rules rm <n>",
                group="project"),
    CommandSpec("/persona", "Persona: your pblocks — switch Persona on/off, choose which pblocks "
                "this chat uses, add, discard, delete, or train new ones",
                "usage: /persona · on|off · use|stop|discard|delete <name> · add <path> · train [what you want to work on] · learned|review [name] · forget <id> · change <id> <new words> · apply <file>",
                group="project"),
    CommandSpec("/team", "Aura Teams: your connection, the team's board and its chat page",
                "usage: /team · /team board [--all] · /team chat · /team reports on|off", group="project"),
    CommandSpec("/decision", "record a decision on this chat's team board task",
                "usage: /decision <what was decided>", group="project"),
    CommandSpec("/todos", "this chat's plan (when the plan switch is on)",
                "usage: /todos", group="project"),
    CommandSpec("/agents", "show AGENTS.md standing instructions",
                "usage: /agents", group="project"),
    CommandSpec("/tools", "tool groups: which are sent to the model, switch them",
                "usage: /tools · /tools on|off|auto <group> [permanent] · /tools list",
                group="project"),
    CommandSpec("/skills", "list your skills; turn one, or the everyday ones, on/off",
                "usage: /skills · /skills on|off <name> · /skills everyday on|off", group="project"),
    CommandSpec("/memory", "how Aura remembers, what it forgot — and forget something",
                "usage: /memory  ·  /memory forget <words>", group="project"),
    CommandSpec("/audit", "the action chain: what it did, to what, what survived",
                "usage: /audit [N]", group="project"),
    CommandSpec("/feedback", "report a problem or idea — opens a filled-in "
                "GitHub page; you press Create",
                "usage: /feedback <text>", group="session",
                example="try: /feedback the report needs a severity filter"),
    CommandSpec("/diff", "what changed: in fullscreen a panel beside the chat; else the last snapshot vs the file",
                "usage: /diff [sha]", group="project"),
    CommandSpec("/undo", "take back Aura's last edit; your own changes stay",
                "usage: /undo  ·  /undo <id> puts a file back to a saved version (/diff lists them)", group="project"),
    CommandSpec("/rewind", "rewind the conversation to an earlier step",
                "usage: /rewind <seq>  ·  bare shows the current seq",
                group="project"),
    CommandSpec("/fork", "copy this chat up to a step into a new chat (its own id; remembers where it came from)",
                "usage: /fork [seq]", group="project"),
    CommandSpec("/search", "search past chats, with how each one ended",
                "usage: /search <words> [project:all] [after:7d] [file:x] "
                "[outcome:proven]", group="project", shortcut="Ctrl+F"),
    CommandSpec("/reindex", "rebuild the past-chat search index",
                "usage: /reindex", group="project"),
    # --- model ------------------------------------------------------------
    CommandSpec("/model", "switch the AI model mid-chat — context re-checked",
                "usage: /model [name] · /model use <setup> [permanent] · "
                "bare = pick from a menu",
                group="model", example="try: /model"),
    CommandSpec("/prompt", "the prompt this model uses (Aura's own, for every model)",
                "usage: /prompt [show] · /prompt reset (deletes an old tuned copy) — "
                "the model maker's own settings: aura model settings",
                group="model", example="try: /prompt"),
    CommandSpec("/profile", "old name of /model use — switch model setup for this session",
                "usage: /profile [name] [permanent]  ·  bare = pick from a menu",
                group="model"),
    CommandSpec("/connect", "provider switcher with live endpoint status",
                "usage: /connect [part] [permanent]", group="model"),
    CommandSpec("/compact", "free context room now: older messages leave the view (kept in the chat files)",
                "usage: /compact [focus]", group="model"),
    CommandSpec("/prune", "trim old outputs not in use now (free; each can be reopened)",
                "usage: /prune", group="model"),
    CommandSpec("/budget", "show or change usage limits (preset / tool-output / prune / web depth)",
                "usage: /budget [preset <name>] [set <key> <value>] [permanent]", group="model"),
    CommandSpec("/checkpoint", "save a snapshot of the project folder",
                "usage: /checkpoint [label]", group="safety"),
    CommandSpec("/restore", "restore a workspace checkpoint (latest or by id)",
                "usage: /restore [checkpoint-id|latest]", group="safety"),
    CommandSpec("/discuss", "talk only: Aura may read and search to understand, never does the work",
                "usage: /discuss · /discuss on|off", group="model"),
    CommandSpec("/proof", "check the answer before it's given: re-read what it rests on, run the tests",
                "usage: /proof · /proof on|off [permanent]", group="model"),
    CommandSpec("/plan", "plan first, then work through it: a checklist file you can edit",
                "usage: /plan · /plan off · /plan show|open|save|check|continue|close", group="model"),
    CommandSpec("/features", "switch behaviour features on/off; presets",
                "usage: /features [on|off <name> | preset recommended|minimal|off] [permanent]",
                group="model"),
    CommandSpec("/approvals", "saved permissions; save or remove one",
                "usage: /approvals [allow <n> | revoke <id>]", group="model"),
    CommandSpec("/theme", "switch the display theme",
                "usage: /theme [name]  ·  bare shows current + options",
                group="model"),
    CommandSpec("/debug", "show full tool output (on/off)",
                "usage: /debug", group="model"),
    # --- session ----------------------------------------------------------
    CommandSpec("/rename", "a title for this chat (its id stays)",
                "usage: /rename <title>", group="session",
                example="try: /rename login-bug-fix", aliases=("/title",)),
    CommandSpec("/export", "this chat (or any by #id) to md or jsonl, keys scrubbed",
                "usage: /export [#id] [md|jsonl] [path]", group="session"),
    CommandSpec("/steer", "course-correct the running task mid-turn",
                "usage: /steer <message>", group="session"),
    CommandSpec("/powerup", "one contextual tip about a feature you haven't used",
                "usage: /powerup", group="session"),
]

# One command per job: overlapping commands were merged into one. The old names
# still work — they just aren't listed.
HIDDEN = {"/assist", "/discuss", "/checkpoint", "/restore", "/machine", "/insights",
          "/receipt", "/audit", "/proof", "/research", "/scope", "/vault",
          "/features", "/findaway", "/budget", "/debug", "/profile", "/blueprint",
          "/reindex", "/delete", "/steer", "/prune"}
_MERGED = {
    "/mode": ("the mode (build, plan or discuss) and the permissions "
              "(L1 every change · L2 risky steps · L3 works on its own)",
              "usage: /mode · /mode build|plan|discuss · /mode L1|L2|L3"),
    "/plan": ("plan mode: Aura reads and plans, changes nothing, and writes a checklist file with "
              "phases — /plan off goes back to work",
              "usage: /plan · /plan off · /plan show · open (edit it yourself) · save (in your project) · "
              "check (the steps nobody checked) · continue (an unfinished one, in this chat) · close (stop following it)"),
    "/todos": ("this chat's step-by-step plan list: on or off, and what's on it",
               "usage: /todos · /todos on|off [permanent]"),
    "/rewind": ("go back: the chat to an earlier step, or the files to a saved point",
                "usage: /rewind <step> · /rewind files [id] · /rewind save"),
    "/status": ("where things stand: mode, model, context, spend — and the machine",
                "usage: /status · /status machine on|off"),
    "/usage": ("tokens and spend for this chat · stats for the whole session",
               "usage: /usage · /usage stats"),
    "/results": ("what was done and whether it was checked · run summaries · the action log · "
                 "the check before answering",
                 "usage: /results · /results run [verify] · /results log · /results check on|off"),
    "/web": ("the web: search services, research depth, allowed sites, saved logins",
             "usage: /web · /web open|all on|off · /web research basic|normal|deep · "
             "/web sites add|remove <site> · /web logins"),
    "/settings": ("Aura's options: list, find, set, reset, undo — feature switches and limits too",
                  "usage: /settings · find|set|reset|undo … · /settings features · "
                  "/settings findaway on|off · /settings limits"),
    "/display": ("how much the chat shows: simple, detailed, everything, or full tool output; "
                 "thinking on/off",
                 "usage: /display simple|detailed|everything|full · /display thinking on|off"),
    "/cron": ("scheduled jobs: a card each — add, pause, resume, remove, run · ready-made templates",
              "usage: /cron · /cron add <when> <task> · pause|resume|remove|run <id> · /cron templates"),
    "/search": ("search past chats, with how each one ended",
                "usage: /search <words> · /search reindex"),
    "/context": ("what fills the context window · /context prune trims old outputs",
                 "usage: /context · /context prune"),
}
# the merged command's words → the command that does it
ROUTES: dict[str, dict[str, str]] = {
    "/mode": {"l1": "/assist L1", "l2": "/assist L2", "l3": "/assist L3", "discuss": "/discuss on"},
    "/todos": {"on": "/todo-switch on", "off": "/todo-switch off"},
    "/rewind": {"save": "/checkpoint", "files": "/restore"},
    "/status": {"machine": "/machine"},
    "/usage": {"stats": "/insights"},
    "/results": {"run": "/receipt", "log": "/audit", "check": "/proof"},
    "/web": {"research": "/research", "sites": "/scope", "logins": "/vault"},
    "/settings": {"features": "/features", "findaway": "/findaway", "limits": "/budget"},
    "/display": {"full": "/debug"},
    "/cron": {"templates": "/blueprint"},
    "/search": {"reindex": "/reindex"},
    "/context": {"prune": "/prune"},
}


def _merge() -> None:
    import dataclasses
    keep = []
    for c in COMMANDS:
        if c.name in HIDDEN:
            continue
        if c.name in _MERGED:
            d, u = _MERGED[c.name]
            c = dataclasses.replace(c, desc=d, usage=u)
        keep.append(c)
    keep.append(CommandSpec(
        "/review", "a second look at the changes: finds bugs, checks each one against the "
        "code, ranks them — changes nothing",
        "usage: /review · /review <file|folder> · /review commit <id> · /review branch [base] "
        "· /review <what to look at most> · /review fix (fix what the last review found)", group="project", example="try: /review"))
    keep.append(CommandSpec(
        "/editor", "connect an editor (Zed, JetBrains IDEs) — it runs Aura as its agent; Aura "
        "writes the editor's setting after your yes",
        "usage: /editor · /editor zed|jetbrains", group="project", example="try: /editor zed"))
    keep.append(CommandSpec(
        "/worktree", "a separate git copy of the project for this chat's work — new, list, "
        "done (merge, keep or remove)",
        "usage: /worktree · /worktree new [name] · /worktree list · /worktree done",
        group="project", example="try: /worktree new login-fix"))
    COMMANDS[:] = keep


_merge()


def route(line: str) -> str:
    """'/web sites add x' → '/scope add x': a merged command's word reaches
    the command that does it. Anything else comes back unchanged."""
    parts = str(line or "").split()
    if len(parts) < 2:
        return line
    head = parts[0].lower()
    head = "/" + _ALIASES.get(head.lstrip("/"), head).lstrip("/")
    to = ROUTES.get(head, {}).get(parts[1].lower())
    return " ".join([to] + parts[2:]) if to else line


_DAILY_FIVE = ["/help", "/model", "/undo", "/status", "/exit"]

_ALIASES: dict[str, str] = {
    a.lstrip("/"): c.name for c in COMMANDS for a in c.aliases
}


def get(name: str) -> CommandSpec | None:
    n = name.lower().lstrip("/")
    n = _ALIASES.get(n, n).lstrip("/")   # Alias values are canonical names
    n = f"/{n}"
    for c in COMMANDS:
        if c.name == n:
            return c
    return None


def groups() -> dict[str, list[CommandSpec]]:
    ordered: dict[str, list[CommandSpec]] = {}
    for g in ("basics", "project", "model", "safety", "session"):
        ordered[g] = [c for c in COMMANDS if c.group == g]
    return ordered


def daily_five() -> list[CommandSpec]:
    by_name = {c.name: c for c in COMMANDS}
    return [by_name[n] for n in _DAILY_FIVE]


# a copy of Aura shipped without Aura Teams has no /team or /decision
def _without_teams() -> None:
    from .editions import teams_present
    if not teams_present():
        COMMANDS[:] = [c for c in COMMANDS if c.name not in ("/team", "/decision")]


_without_teams()
