"""update_tool.py — `aura_update`: update Aura by asking.

  check what is installed and what the newest release is — reads one
            small file, changes nothing, no card
  update a card (current → new, from where, checked how, and what of Aura
            closes for it) — on a yes the package is downloaded and checked,
            every other open chat and service closes (chats save first),
            the package installs, the new version is started once to check
            it (the one from before comes back by itself if it doesn't
            start), the services start again, and this chat closes too
            (saved) so nothing keeps running the old version
  rollback a card — back to the package kept from before, the same way
"""
from __future__ import annotations

from ..mediator import BlastRadius, Mediator, ToolSpec


def register(mediator: Mediator, dispatch: dict) -> None:
    from .. import __version__
    from .. import updater as U

    def ask(title: str, why: str) -> bool:
        if mediator.approver is None:
            return False
        from .. import ask_card as C
        from ..approvals import ask_operator
        ok, _ = ask_operator(mediator.root, mediator.approver, "aura_update", {"what": title}, "G2",
                             title, why, allow_always=False, heading="update Aura",
                             card=C.plain(title[:1].upper() + title[1:] + "?", why[:1].upper() + why[1:],
                                          "Go back" if title.startswith("go back") else "Update", "Not now"))
        return ok

    def closes_line() -> tuple[list, bool, str]:
        from ..lifecycle import describe_running, running_for_update
        rows, hub_up = running_for_update()
        names = describe_running(rows, hub_up)
        return rows, hub_up, ("Everything of Aura closes first so nothing runs the old version: "
                              + ("; ".join(names) + "; " if names else "")
                              + "and this chat (saved — open Aura again to go on). ")

    def install_and_close(wheel, version, rows, hub_up, verb="updated") -> str:
        import os
        from .. import running as R
        from ..lifecycle import close_for_update
        said: list[str] = []
        close_for_update(rows, hub_up, out=said.append)
        res = U.install(wheel, version, lay=U.layout() or {}, verb=verb)
        R.ask_stop(os.getpid())                 # This chat saves and closes too
        return " ".join(x.strip() for x in said) + " " + res["message"] + \
            " — this chat is closing now (saved)."

    def aura_update(args) -> str:
        action = str(args.get("action") or "check").strip().lower()
        lay = U.layout() or {}
        if lay.get("method") != "uv-tool":
            return ("this Aura wasn't installed by Aura's installer (pip, a container or a source "
                    "folder), so it can't update itself — say how that install is updated: pip "
                    "install -U, a newer container image, or git pull in the folder.")
        if action == "rollback":
            t = U.rollback_target()
            if not t:
                return f"no earlier version is kept here (this is {__version__}) — nothing to go back to."
            v, wheel = t
            rows, hub_up, closes = closes_line()
            if not ask(f"go back to Aura {v}", f"{__version__} → {v}, the package kept from before "
                       "(its checksum still matches). " + closes + "Your chats and settings stay."):
                return "the user said no — nothing changed."
            return install_and_close(wheel, v, rows, hub_up, verb="went back")
        info = U.check(lay)
        if not info["ok"]:
            return "couldn't check for an update: " + info["error"]
        if not info["newer"]:
            return U.nothing_newer(info) + " — nothing to update."
        if action != "update":
            return (f"Aura {info['latest']} is out (this is {__version__}; the user gets {info['path']} "
                    "versions — the setting updates.path). Updating asks the user "
                    "first; their chats and settings stay.")
        rows, hub_up, closes = closes_line()
        if not ask(f"update Aura {__version__} → {info['latest']}",
                   f"from {info['base']} — the package's SHA-256 is checked against the release's "
                   "SHA256SUMS before anything is installed. " + closes + "Your chats, settings, "
                   "keys and projects stay; if the new version doesn't start, the one from before "
                   "comes back by itself."):
            return "the user said no — nothing changed."
        try:
            wheel = U.download(info)
        except Exception as e:                          # noqa: BLE001
            return f"not updated: {e}"
        return install_and_close(wheel, info["latest"], rows, hub_up)

    mediator.register(ToolSpec("aura_update", BlastRadius.READ, lambda a: None), plan_safe=True)
    dispatch["aura_update"] = aura_update
