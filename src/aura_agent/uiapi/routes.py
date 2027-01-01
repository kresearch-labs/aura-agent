"""Route table and dispatch under api/v1 (plan Part C).

Every route in this module: bad input → 400 "bad_field"; the engine refusing →
422 with the engine's own words (Refused); off.table → 404 unknown_route.
"""

from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from urllib.parse import parse_qs

from . import agents, aura, chats, commands, files, insights, library, models, persona, projects, requests_api, safety, scheduled, view_state, work
from .errors import Refused


def _load_schemas() -> dict:
    base = Path(__file__).parent / "schema"
    out = {}
    for p in base.glob("*.json"):
        out[p.stem] = json.loads(p.read_text(encoding="utf-8"))
    return out


_SCHEMAS = _load_schemas()
_BODY_ERROR = object()


class Route:
    def __init__(self, method: str, pattern: str, handler, request_schema: str | None = None):
        self.method = method
        self.pattern = pattern              # e.g. "chats:id/messages"
        self.handler = handler
        self.request_schema = request_schema

    def match(self, method: str, parts: list[str]) -> dict | None:
        if method != self.method:
            return None
        want = self.pattern.split("/")
        if len(want) != len(parts):
            return None
        params = {}
        for w, p in zip(want, parts):
            if w.startswith(":"):
                params[w[1:]] = p
            elif w != p:
                return None
        return params


    def path_match(self, parts: list[str]) -> bool:
        """Pattern match ignoring the method (the 405 answer when path fits)."""
        want = self.pattern.split("/")
        if len(want) != len(parts):
            return False
        return all(w.startswith(":") or w == p for w, p in zip(want, parts))


# The table — the phase-3 routes; phases 4–9 hang theirs here next.

ROUTES = [
    Route("GET", "hello", lambda h, app, q, b:           _hello(h, app)),
    Route("POST", "open-code", lambda h, app, q, b:      _open_code(h, app),
          "quit.request"),
    Route("POST", "quit", lambda h, app, q, b:           _quit(h, app, b),
          "app-quit.request"),
    Route("GET", "view", lambda h, app, q, b:            view_state.view_get(h, app)),
    Route("POST", "view", lambda h, app, q, b:           view_state.view_save(h, app, b),
          "view.request"),
    Route("POST", "open-link", lambda h, app, q, b:      _open_link(h, app, b),
          "open-link.request"),
    Route("GET", "chats", lambda h, app, q, b:           chats.chats_list(h, app, q)),
    Route("POST", "chats", lambda h, app, q, b:          chats.chats_create(h, app, b),
          "chats.create.request"),
    Route("GET", "chats/:id", lambda h, app, q, b:       chats.chat_read(h, app, b["id"], q)),
    Route("POST", "chats/:id/messages", lambda h, app, q, b: chats.chat_messages(h, app, b["id"], b),
          "chats.messages.request"),
    Route("POST", "chats/:id/stop", lambda h, app, q, b:  chats.chat_stop(h, app, b["id"], b),
          "chats.stop.request"),
    Route("POST", "chats/:id/steer", lambda h, app, q, b: chats.chat_steer(h, app, b["id"], b),
          "chats.steer.request"),
    Route("POST", "chats/:id/take-back", lambda h, app, q, b: chats.chat_take_back(h, app, b["id"], b),
          "chats.take-back.request"),
    Route("POST", "chats/:id/retry", lambda h, app, q, b: chats.chat_retry(h, app, b["id"], b),
          "chats.retry.request"),
    Route("POST", "chats/:id/rename", lambda h, app, q, b: chats.chat_rename(h, app, b["id"], b),
          "chats.rename.request"),
    Route("POST", "chats/:id/pin", lambda h, app, q, b:   chats.chat_pin(h, app, b["id"], b),
          "chats.pin.request"),
    Route("POST", "chats/:id/archive", lambda h, app, q, b: chats.chat_archive(h, app, b["id"], b),
          "chats.archive.request"),
    Route("POST", "chats/:id/delete", lambda h, app, q, b: chats.chat_delete(h, app, b["id"], b),
          "chats.delete.request"),
    Route("POST", "chats/:id/restore", lambda h, app, q, b: chats.chat_restore(h, app, b["id"], b),
          "chats.restore.request"),
    Route("POST", "chats/:id/seen", lambda h, app, q, b:  chats.chat_seen(h, app, b["id"], b),
          "quit.request"),
    Route("POST", "chats/:id/fork", lambda h, app, q, b:  chats.chat_fork(h, app, b["id"], b),
          "chats.fork.request"),
    Route("POST", "chats/:id/rewind", lambda h, app, q, b: chats.chat_rewind(h, app, b["id"], b),
          "chats.rewind.request"),
    Route("POST", "chats/:id/activate-authorization",
          lambda h, app, q, b: chats.chat_activate_authorization(h, app, b["id"], b),
          "chats.activate-authorization.request"),
    Route("POST", "chats/:id/export", lambda h, app, q, b: chats.chat_export(h, app, b["id"], b),
          "chats.export.request"),
    Route("GET", "chats/:id/settings", lambda h, app, q, b: chats.chat_settings_get(h, app, b["id"], q)),
    Route("POST", "chats/:id/settings", lambda h, app, q, b: chats.chat_settings_post(h, app, b["id"], b),
          "chats.settings-post.request"),
    Route("POST", "chats/:id/command", lambda h, app, q, b: commands.command(h, app, b["id"], b),
          "command.request"),
    Route("POST", "chats/:id/shell", lambda h, app, q, b: commands.shell(h, app, b["id"], b),
          "shell.request"),
    Route("POST", "chats/:id/attachments", lambda h, app, q, b: files.upload(h, app, b["id"], b),
          "attachments.request"),
    Route("GET", "requests", lambda h, app, q, b:         requests_api.requests_list(h, app, q)),
    Route("POST", "requests/:id", lambda h, app, q, b:    requests_api.request_answer(h, app, b["id"], b),
          "request.answer.request"),
    Route("GET", "files/:store/:id", lambda h, app, q, b: files.file_get(h, app, b["store"], b["id"])),
    Route("GET", "complete/commands", lambda h, app, q, b: commands.complete(h, app, q)),
    Route("GET", "complete/files", lambda h, app, q, b:   files.complete_files(h, app, q)),
    Route("GET", "history", lambda h, app, q, b:          chats.history_list(h, app, q)),
    Route("GET", "commands", lambda h, app, q, b:          _commands(h)),
    # --- the right panel -------------------------------------------
    Route("GET", "chats/:id/todo", lambda h, app, q, b:      chats.chat_todo(h, app, b["id"], q)),
    Route("POST", "chats/:id/plan", lambda h, app, q, b:     chats.plan_change(h, app, b["id"], b),
          "plan.request"),
    Route("GET", "plans", lambda h, app, q, b:               chats.plans_open(h, app, q)),
    Route("GET", "chats/:id/changed", lambda h, app, q, b:   chats.chat_changed(h, app, b["id"], q)),
    Route("POST", "chats/:id/open-file", lambda h, app, q, b: chats.open_changed(h, app, b["id"], b),
          "open-file.request"),
    Route("GET", "processes", lambda h, app, q, b:        work.processes_list(h, app, q)),
    Route("GET", "processes/:id/output", lambda h, app, q, b: work.process_output(h, app, b["id"], q)),
    Route("POST", "processes/:id/input", lambda h, app, q, b: work.process_input(h, app, b["id"], b),
          "process-input.request"),
    Route("POST", "processes/:id/stop", lambda h, app, q, b: work.process_stop(h, app, b["id"], b),
          "processes.stop.request"),
    Route("POST", "processes/:id/restart", lambda h, app, q, b: work.process_restart(h, app, b["id"], b),
          "process-restart.request"),
    Route("GET", "agents", lambda h, app, q, b:          agents.agents_list(h, app, q)),
    Route("POST", "agents/:id/steer", lambda h, app, q, b: agents.agents_steer(h, app, b["id"], b),
          "agents-steer.request"),
    Route("POST", "agents/:id/stop", lambda h, app, q, b: agents.agents_stop(h, app, b["id"], b),
             "agents.stop.request"),
    Route("POST", "agents/:id/collect", lambda h, app, q, b: agents.agents_collect(h, app, b["id"], b),
          "agents.collect.request"),
    Route("POST", "agents/clear", lambda h, app, q, b: agents.agents_clear(h, app),
          "agents.clear.request"),
    Route("GET", "environment", lambda h, app, q, b:     aura.environment(h, app)),
    Route("GET", "team/status", lambda h, app, q, b:     aura.team_status(h, app, q.get("fresh") == "1")),
    Route("GET", "chats/:id/diff", lambda h, app, q, b:   chats.chat_diff(h, app, b["id"], q)),
    Route("POST", "chats/:id/diff/hunk", lambda h, app, q, b: chats.diff_hunk(h, app, b["id"], b),
          "diff-hunk.request"),
    Route("POST", "chats/:id/undo-step", lambda h, app, q, b: chats.undo_step(h, app, b["id"], b),
          "undo-step.request"),
    Route("GET", "checkpoints", lambda h, app, q, b:     work.checkpoints_list(h, app, q)),
    Route("POST", "checkpoints", lambda h, app, q, b:    work.checkpoints_create(h, app, b),
          "checkpoints-create.request"),
    Route("GET", "chats/:id/tabs", lambda h, app, q, b:  work.tabs_used(h, app, b["id"])),
    Route("GET", "browser/view", lambda h, app, q, b:    work.browser_view(h, app, q)),
    Route("GET", "report", lambda h, app, q, b:          work.report(h, app, q)),
    Route("POST", "receipts/verify", lambda h, app, q, b: work.report_verify(h, app, b),
          "receipts-verify.request"),
    Route("POST", "report/verify", lambda h, app, q, b:  work.report_verify(h, app, b),
          "report.verify.request"),
    # --- the rail views ---------------------------------------------
    Route("GET", "projects", lambda h, app, q, b:        projects.projects_list(h, app, q)),
    Route("POST", "projects/open", lambda h, app, q, b:  projects.projects_open(h, app, b),
          "projects-open.request"),
    Route("POST", "projects/move", lambda h, app, q, b:  projects.projects_move(h, app, b),
          "projects-move.request"),
    Route("POST", "projects/forget", lambda h, app, q, b: projects.projects_forget(h, app, b),
          "projects-forget.request"),
    Route("GET", "profiles", lambda h, app, q, b:        projects.profiles_list(h, app, q)),
    Route("POST", "profiles", lambda h, app, q, b:       projects.profiles_create(h, app, b),
          "profiles-create.request"),
    Route("POST", "profiles/open", lambda h, app, q, b:  projects.profiles_open(h, app, b),
          "profiles-open.request"),
    Route("POST", "profiles/delete", lambda h, app, q, b: projects.profiles_delete(h, app, b),
          "profiles-delete.request"),
    Route("GET", "memory", lambda h, app, q, b:          projects.memory_list(h, app, q)),
    Route("POST", "notebook/memory", lambda h, app, q, b: projects.memory_forget(h, app, b),
          "notebook-memory-forget.request"),
    Route("POST", "memory/forget", lambda h, app, q, b:  projects.memory_forget(h, app, b),
          "memory-forget.request"),
    Route("GET", "notebook", lambda h, app, q, b:        projects.notebook_get(h, app, q)),
    Route("POST", "notebook/standing/open", lambda h, app, q, b: projects.notebook_standing_open(h, app, b),
          "notebook-standing-open.request"),
    Route("POST", "notebook/rules", lambda h, app, q, b: projects.notebook_rules(h, app, b),
          "rules.request"),
    Route("GET", "library/skills", lambda h, app, q, b:  library.skills_list(h, app, q)),
    Route("POST", "library/skills/trust", lambda h, app, q, b: library.skills_trust(h, app, b),
          "skills-trust.request"),
    Route("GET", "library/skills/read", lambda h, app, q, b: library.skills_read(h, app, q)),
    Route("POST", "library/skills/switch", lambda h, app, q, b: library.skills_switch(h, app, b),
          "library-switch.request"),
    Route("POST", "library/skills/import", lambda h, app, q, b: library.skills_import(h, app, b),
          "library-skills-import.request"),
    Route("GET", "library/mcp", lambda h, app, q, b:     library.mcp_list(h, app, q)),
    Route("POST", "library/mcp/search", lambda h, app, q, b: library.mcp_search(h, app, b),
          "mcp-search.request"),
    Route("POST", "library/mcp/add", lambda h, app, q, b: library.mcp_add(h, app, b),
          "mcp-add.request"),
    Route("POST", "mcp/sign-in", lambda h, app, q, b:    library.mcp_sign_in(h, app, b),
          "mcp-sign-in.request"),
    Route("POST", "library/mcp/check", lambda h, app, q, b: library.mcp_check(h, app, b),
          "library-verify.request"),
    Route("POST", "library/mcp/switch", lambda h, app, q, b: library.mcp_switch(h, app, b),
          "library-switch.request"),
    Route("POST", "library/mcp/key", lambda h, app, q, b: library.mcp_key(h, app, b),
          "library-mcp-key.request"),
    Route("POST", "library/mcp/remove", lambda h, app, q, b: library.mcp_remove(h, app, b),
          "mcp-remove.request"),
    Route("GET", "library/tools", lambda h, app, q, b:   library.tools_list(h, app, q)),
    Route("POST", "library/tools", lambda h, app, q, b:  library.tools_toggle(h, app, b),
          "tools-toggle.request"),
    Route("GET", "library/commands", lambda h, app, q, b: library.commands_list(h, app, q)),
    Route("POST", "library/commands/open", lambda h, app, q, b: library.commands_open(h, app, b),
          "library-commands-open.request"),
    Route("GET", "library/hooks", lambda h, app, q, b:   library.hooks_list(h, app, q)),
    Route("POST", "library/hooks/toggle", lambda h, app, q, b: library.hooks_toggle(h, app, b),
          "library-hooks-toggle.request"),
    Route("GET", "library/find", lambda h, app, q, b:   library.skills_find(h, app, q)),
    Route("POST", "library/add", lambda h, app, q, b:   library.skills_add(h, app, b),
          "library-add.request"),
    Route("POST", "library/verify", lambda h, app, q, b: library.skills_verify(h, app, b),
          "library-verify.request"),
    Route("GET", "library/keys", lambda h, app, q, b:   library.keys_list(h, app, q)),
    Route("POST", "library/keys/make", lambda h, app, q, b: library.keys_make(h, app, b),
          "library-keys-make.request"),
    Route("POST", "library/keys/sign", lambda h, app, q, b: library.keys_sign(h, app, b),
          "library-keys-sign.request"),
    Route("POST", "library/tools/park", lambda h, app, q, b: library.tools_park(h, app, b),
          "library-tools-park.request"),
    Route("GET", "jobs", lambda h, app, q, b:            scheduled.jobs_list(h, app, q)),
    Route("POST", "jobs", lambda h, app, q, b:           scheduled.jobs_add(h, app, b),
          "jobs-add.request"),
    Route("POST", "jobs/:id", lambda h, app, q, b:       scheduled.jobs_op(h, app, b["id"], b),
          "jobs-op.request"),
    Route("GET", "jobs/blueprints", lambda h, app, q, b: scheduled.blueprints_list(h, app, q)),
    Route("POST", "jobs/blueprints", lambda h, app, q, b: scheduled.blueprints_add(h, app, b),
          "blueprint-add.request"),
    Route("GET", "jobs/runner", lambda h, app, q, b:     scheduled.runner_state(h, app, q)),
    Route("POST", "agents/dispatch", lambda h, app, q, b: scheduled.agents_dispatch(h, app, b),
          "agents-dispatch.req"),
    # --- the pages ---------------------------------------------------
    Route("GET", "options", lambda h, app, q, b:        safety.options_list(h, app, q)),
    Route("POST", "options", lambda h, app, q, b:       safety.options_set(h, app, b),
          "options-set.request"),
    Route("GET", "options/find", lambda h, app, q, b:   safety.options_find(h, app, q)),
    Route("POST", "options/undo", lambda h, app, q, b:  safety.options_undo(h, app, b),
          "options.undo.request"),
    Route("GET", "safety", lambda h, app, q, b:         safety.safety_overview(h, app, q)),
    Route("GET", "safety/doctor", lambda h, app, q, b:  safety.safety_doctor(h, app, q)),
    Route("GET", "safety/report", lambda h, app, q, b:  safety.problem_report(h, app, q)),
    Route("POST", "safety/audit/verify", lambda h, app, q, b: safety.safety_audit_verify(h, app, b),
          "safety-audit-verify.request"),
    Route("GET", "safety/auth", lambda h, app, q, b:    safety.safety_auth(h, app, q)),
    Route("POST", "safety/key", lambda h, app, q, b:    safety.safety_key(h, app, b),
          "safety-key.request"),
    Route("POST", "safety/keystore", lambda h, app, q, b: safety.keystore_change(h, app, b),
          "safety-keystore.request"),
    Route("POST", "safety/site-logins/add", lambda h, app, q, b: safety.site_logins_add(h, app, b),
          "safety-site-logins-add.request"),
    Route("POST", "safety/site-logins/remove", lambda h, app, q, b: safety.site_logins_remove(h, app, b),
          "safety-site-logins-remove.request"),
    Route("GET", "safety/grants", lambda h, app, q, b:  safety.grants_list(h, app, q)),
    Route("POST", "safety/grants/revoke", lambda h, app, q, b: safety.grants_revoke(h, app, b),
          "safety-grants-revoke.request"),
    Route("POST", "safety/grants/allow", lambda h, app, q, b: safety.grants_allow(h, app, b),
          "safety-grants-allow.request"),
    Route("POST", "safety/sites/all", lambda h, app, q, b: safety.sites_all(h, app, b),
          "safety-sites-all.request"),
    Route("POST", "safety/safe-box", lambda h, app, q, b: safety.safe_box_get(h, app, b),
          "safety-safe-box.request"),
    Route("GET", "safety/suggestions", lambda h, app, q, b: safety.suggestions_list(h, app, q)),
    Route("POST", "safety/sites/add", lambda h, app, q, b: safety.sites_add(h, app, b),
          "safety-sites-add.request"),
    Route("POST", "safety/sites/remove", lambda h, app, q, b: safety.sites_remove(h, app, b),
          "safety-sites-remove.request"),
    Route("GET", "safety/protected", lambda h, app, q, b: safety.protected_list(h, app, q)),
    Route("POST", "safety/outside/check", lambda h, app, q, b: safety.outside_check(h, app, b),
          "safety-outside-check.request"),
    Route("POST", "safety/outside/add", lambda h, app, q, b: safety.outside_add(h, app, b),
          "safety-outside-add.request"),
    Route("POST", "safety/outside/remove", lambda h, app, q, b: safety.outside_remove(h, app, b),
          "safety-outside-remove.request"),
    Route("GET", "safety/secrets", lambda h, app, q, b: safety.secrets_state(h, app, q)),
    Route("GET", "insights", lambda h, app, q, b:       safety.insights_overview(h, app, q)),
    Route("GET", "insights/usage", lambda h, app, q, b: safety.insights_usage(h, app, q)),
    Route("GET", "insights/context", lambda h, app, q, b: safety.insights_context(h, app, q)),
    Route("GET", "models", lambda h, app, q, b:         safety.models_list(h, app, q)),
    Route("GET", "setup", lambda h, app, q, b:          safety.setup_state(h, app, q)),
    Route("POST", "models/price", lambda h, app, q, b:  safety.models_price(h, app, b),
          "models-price.request"),
    # --- 9.4: the model cards' depth ------------------------------------------
    Route("POST", "models/use", lambda h, app, q, b:    safety.models_use(h, app, b),
          "models-use.request"),
    Route("POST", "models/test", lambda h, app, q, b:   safety.models_test(h, app, b),
          "models-test.request"),
    Route("GET", "models/prompt", lambda h, app, q, b:  safety.models_prompt_show(h, app, q)),
    Route("POST", "models/prompt", lambda h, app, q, b: safety.models_prompt_reset(h, app, b),
          "models.prompt-reset.request"),
    Route("GET", "new-chat", lambda h, app, q, b:       safety.new_chat_start(h, app, q)),
    Route("GET", "models/choices", lambda h, app, q, b: safety.models_choices(h, app, q)),
    Route("GET", "models/fallback", lambda h, app, q, b: safety.models_fallback(h, app, q)),
    Route("POST", "models/fallback", lambda h, app, q, b: safety.models_fallback_set(h, app, b),
          "models-fallback.request"),
    Route("GET", "models/localfit", lambda h, app, q, b: safety.models_localfit(h, app, q)),
    Route("GET", "models/proxy", lambda h, app, q, b:   safety.models_proxy(h, app, q)),
    Route("POST", "models/proxy", lambda h, app, q, b:  safety.models_proxy_set(h, app, b),
          "models-proxy.request"),
    Route("POST", "models/add", lambda h, app, q, b:    safety.models_add(h, app, b),
          "models-add.request"),
    Route("GET", "updates", lambda h, app, q, b:       safety.updates_check(h, app, q)),
    Route("GET", "updates/check", lambda h, app, q, b: safety.updates_release(h, app, q)),
    Route("POST", "updates/apply", lambda h, app, q, b: safety.updates_apply(h, app, b),
          "updates-apply.request"),
    Route("GET", "licenses", lambda h, app, q, b:       safety.licenses_list(h, app, q)),
    # --- 9.5.x remainder: selftest, bring-over, channels, developer page ------
    Route("POST", "safety/selftest", lambda h, app, q, b: safety.selftest_run(h, app, b),
          "safety-selftest.request"),
    Route("GET", "safety/import-candidates", lambda h, app, q, b:
          safety.import_candidates(h, app, q)),
    Route("POST", "safety/import-preview", lambda h, app, q, b:
          safety.import_preview(h, app, b),
          "safety-import-preview.request"),
    Route("POST", "safety/import-rules", lambda h, app, q, b: safety.import_rules(h, app, b),
          "safety-import-rules.request"),
    Route("POST", "safety/import", lambda h, app, q, b: safety.import_run(h, app, b),
          "safety-import.request"),
    Route("POST", "channels/telegram-chat", lambda h, app, q, b: safety.telegram_chat(h, app, b),
          "channels-telegram-chat.request"),
    Route("GET", "channels", lambda h, app, q, b:       safety.channels_list(h, app, q)),
    Route("POST", "channels", lambda h, app, q, b:      safety.channels_register(h, app, b),
          "channels-register.request"),
    Route("POST", "channels/test", lambda h, app, q, b: safety.channels_test(h, app, b),
          "channels-test.request"),
    Route("POST", "channels/delete", lambda h, app, q, b: safety.channels_delete(h, app, b),
          "channels-delete.request"),
    Route("GET", "channels/phone/approvals", lambda h, app, q, b:
          safety.phone_approvals_list(h, app, q)),
    Route("POST", "channels/phone/approvals/:id", lambda h, app, q, b:
          safety.phone_approval_answer(h, app, b), "channels-phone-approval.request"),
    Route("GET", "dev", lambda h, app, q, b:            safety.dev_page(h, app, q)),
    Route("GET", "dev/regress", lambda h, app, q, b:    safety.dev_regress_list(h, app, q)),
    Route("POST", "dev/regress/record", lambda h, app, q, b:
          safety.dev_regress_record(h, app, b), "dev-regress-record.request"),
    Route("POST", "dev/regress/run", lambda h, app, q, b:
          safety.dev_regress_run(h, app, b), "dev-regress-run.request"),
    Route("POST", "dev/training/export", lambda h, app, q, b:
          safety.dev_training_export(h, app, b), "dev-training-export.request"),
    Route("GET", "dev/eval", lambda h, app, q, b:       safety.dev_eval_list(h, app, q)),
    Route("POST", "dev/eval/check", lambda h, app, q, b:
          safety.dev_eval_check(h, app, b), "dev-eval-check.request"),
    Route("POST", "dev/eval/run", lambda h, app, q, b:
          safety.dev_eval_run(h, app, b), "dev-eval-run.request"),
    Route("POST", "dev/eval/compare", lambda h, app, q, b:
          safety.dev_eval_compare(h, app, b), "dev-eval-compare.request"),
    # --- errors, notices, states ------------------------------------
    Route("GET", "errors/card", lambda h, app, q, b:   safety.error_card(h, app, q)),
    Route("GET", "notify/tier", lambda h, app, q, b:   safety.notify_tier(h, app, q)),
    # --- Persona: the app's structured surface (same engine as /persona) ------
    Route("GET", "persona", lambda h, app, q, b:         persona.state(h, app, q)),
    Route("POST", "persona/enabled", lambda h, app, q, b: persona.set_enabled(h, app, b),
          "persona-enabled.request"),
    Route("POST", "persona/switch", lambda h, app, q, b:  persona.switch(h, app, b),
          "persona-switch.request"),
    Route("POST", "persona/discard", lambda h, app, q, b: persona.discard(h, app, b),
          "persona-discard.request"),
    Route("POST", "persona/delete", lambda h, app, q, b:  persona.delete(h, app, b),
          "persona-delete.request"),
    Route("POST", "persona/add", lambda h, app, q, b:     persona.add(h, app, b),
          "persona-add.request"),
    Route("GET", "persona/lessons", lambda h, app, q, b:  persona.lessons(h, app, q)),
    Route("POST", "persona/apply", lambda h, app, q, b:   persona.apply(h, app, b),
          "persona-apply.request"),
    Route("POST", "persona/forget", lambda h, app, q, b:  persona.forget(h, app, b),
          "persona-forget.request"),
    Route("POST", "persona/change", lambda h, app, q, b:  persona.change(h, app, b),
          "persona-change.request"),
]


def _drain(h) -> None:
    """Keep-alive hygiene: a POST body left unread desynchronises the next
    request on the connection (seen live: 2nd reuse → 405). Schema-less
    routes never call _read_body, so drain here once, before the handler."""
    try:
        n = int(h.headers.get("Content-Length", "0") or 0)
    except ValueError:
        n = 0
    if n > 0:
        try:
            h.rfile.read(n)
        except (OSError, socket.timeout):
            pass


def _commands(h) -> None:  # GET api/v1/commands — palette content
    from ..command_registry import COMMANDS
    rows = [{"name": c.name, "desc": c.desc, "usage": c.usage, "group": c.group,
             "example": c.example or "", "aliases": list(c.aliases),
             "shortcut": c.shortcut} for c in COMMANDS if c.name not in commands.NOT_HERE]
    h.answer(200, json.dumps({"commands": rows}).encode("utf-8"),
             "application/json; charset=utf-8")


def _app_note(app) -> dict:  # Part C: hello.project
    from .. import paths
    eng = Path(app.runtimes.eng) if app.runtimes is not None else None
    ws = getattr(app, "workspace", None) or (paths.workspace_for(eng) if eng is not None else None)
    if ws is None:
        return {"id": "", "name": "", "folder": ""}
    import hashlib
    wstr = str(ws)
    return {"id": hashlib.sha256(wstr.encode()).hexdigest()[:8],
            "name": ("No project" if eng is not None and eng.resolve() == paths.no_project_dir().resolve()
                     else ws.name), "folder": wstr}


def _keys_locked() -> bool:
    from .. import keystore
    try:
        return keystore.locked()
    except Exception:                        # noqa: BLE001 - the app still opens
        return False


def _hello(h, app) -> None:  # GET api/v1/hello — auth already done by the gate
    from .. import __version__, paths
    from ..options import get as _oget
    try:
        theme = str(_oget("look.theme") or "auto")
    except Exception:                        # noqa: BLE001 - option may not exist
        theme = "auto"
    from .. import profile_store
    profile = getattr(app, "profile", None) or \
        getattr(getattr(app, "runtimes", None), "profile_name", None) or \
        profile_store.active_name()
    h.answer(200, json.dumps({
        "api": 1, "version": __version__, "profile": str(profile),
        "work_profile": getattr(app, "work_profile", None) or paths.profile_name(),
        "project": _app_note(app), "theme": theme, "keys_locked": _keys_locked()
    }).encode(), "application/json; charset=utf-8")


def _open_code(h, app) -> None:
    """Issue a fresh single-use browser sign-in code to an authenticated face."""
    h.answer(200, json.dumps({"code": app.gate.new_code()}).encode(),
             "application/json; charset=utf-8")


def _quit(h, app, body) -> None:  # POST api/v1/quit — shut down chat first (plan 2.6)
    import logging, threading
    if body.get("if_unused"):
        from ..uiserver.launch import _in_use
        if _in_use(app.runtimes):
            h.answer(200, b'{"ok": false, "error": "in use"}', "application/json; charset=utf-8")
            return
    logging.getLogger(__name__).info("app asked to quit by the window")
    h.answer(200, b'{"ok": true}', "application/json; charset=utf-8")
    bus = getattr(getattr(app, "runtimes", None), "bus", None)
    if bus is not None:
        bus.publish(None, "engine_lost", {})
    if getattr(app, "on_quit", None) is not None:
        threading.Thread(target=app.on_quit, daemon=True,
                         name="aura-app-quit").start()


def _open_link(h, app, body) -> None:  # Plan 3.3's opening-links lane
    url = str(body["url"])
    import webbrowser
    webbrowser.open(url)
    h.answer(200, b'{"ok": true}', "application/json; charset=utf-8")


def dispatch(h, app, method: str, path: str, raw_path: str) -> bool:
    """Answer a /api/v1/... route; True when the route existed. False → 404."""
    parts = path[len("/api/v1/"):] if path.startswith("/api/v1/") else path
    qstr = ""
    if "?" in parts:
        parts, qstr = parts.split("?", 1)     # Split query FIRST (a?value may hold '/')
    parts = parts.rstrip("/").split("/")
    query = {k: v[0] for k, v in parse_qs(qstr).items()}
    body = None
    for route in ROUTES:
        params = route.match(method, parts)
        if params is None:
            continue
        if method == "POST" and app._body_check(h) is False:
            return True
        if route.request_schema is not None:
            body = _read_body(h)
            if body is _BODY_ERROR:
                return True                 # The 400 already went out
            problem = _check_request(route.request_schema, h, body)
            if problem is None:
                return True                 # The 400 already went out
        else:
            _drain(h)                       # Unread body would poison keep-alive
        body = dict(body or {})
        body.update(params)
        route.handler(h, app, query, body)
        return True
    for route in ROUTES:                    # Right path, wrong verb → 405
        if route.path_match(parts):
            try:
                unread = int(h.headers.get("Content-Length", "0") or 0)
            except ValueError:
                unread = 0
            from ..uiserver.http import BODY_MAX
            if unread > BODY_MAX:
                h.close_connection = True      # Never wait for an oversized wrong-method body
            else:
                _drain(h)
            _error(h, 405, "method not allowed", "method")
            return True
    if method == "POST" and app._body_check(h) is False:
        return True                         # Unknown write: keep the global body gate
    _drain(h)                               # 404 with an unread body → same
    return False


def _read_body(h):
    raw = getattr(h, "_body_bytes", None)
    if raw is None:
        n = int(h.headers.get("Content-Length", "0") or 0)
        raw = h.rfile.read(n) if n else b""
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except (json.JSONDecodeError, UnicodeDecodeError):
        _error(h, 400, "That isn't JSON.", "bad_json")
        return _BODY_ERROR


def _check_request(name: str, h, body):
    from .check import validate
    schema = _SCHEMAS.get(name)
    if schema is None:
        return body
    prob = validate(schema, body)
    if prob:
        _error(h, 400, prob, "bad_field")
        return None
    return body


def _error(h, code: int, words: str, code_name: str) -> None:
    h.answer(code, json.dumps({"error": words, "code": code_name}).encode(),
             "application/json; charset=utf-8")
