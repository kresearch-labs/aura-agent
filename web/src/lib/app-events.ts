import { ui } from "./state.svelte";
import { fetchApi } from "./api";
import { isCurrentChatEvent } from "./chat-events";
import { receiveDeferredCommandResult } from "./commands";

type ActivityState = typeof ui.activity & { budgetUsed?: number; budgetCeiling?: number };
function currentActivity(): ActivityState { return ui.activity as ActivityState; }
type PanelCheck = { kind: string; status: string; detail?: string; command?: string };
type PanelRunEnd = NonNullable<typeof ui.lastRunEnd> & { checks?: PanelCheck[] };
function updateCheck(kind: string, status: string, detail = "", command = "") {
  const before = (ui.lastRunEnd ?? {}) as PanelRunEnd;
  const rows = (before.checks ?? []).filter((row) => row.kind !== kind);
  rows.push({ kind, status, ...(detail ? { detail } : {}), ...(command ? { command } : {}) });
  ui.lastRunEnd = { ...before, checks: rows } as PanelRunEnd;
}

// The global /api/v1/events stream contains several chats. Only this shared
// subscription owns shell activity; chat notices and list refreshes stay global.
export function subscribeAppEvents(onChatsChanged: () => void | Promise<void>): () => void {
  const src = new EventSource("/api/v1/events");   // EventSource: cookie+Origin gate
  let active = true;
  let noticeQueue: Promise<void> = Promise.resolve();
  // A short drop heals by itself; after that Aura is really gone, and the page
  // says so. A goodbye from Aura (quit) is final at once.
  let gone: ReturnType<typeof setTimeout> | undefined;
  src.onopen = () => { clearTimeout(gone); gone = undefined; ui.engine = "up"; };
  src.onerror = () => {
    if (ui.engine === "stopped") return;
    ui.engine = "reconnecting";
    gone ??= setTimeout(() => { if (active) ui.engine = "stopped"; }, 10_000);
  };
  const onEv = (handler: (data: Record<string, unknown>) => void) => (ev: MessageEvent) => {
    let data: Record<string, unknown> = {};
    try { data = ev.data ? JSON.parse(ev.data) : {}; } catch { /* stray ping frame */ }
    handler(data);
  };
  const onChatEv = (handler: (data: Record<string, unknown>) => void) =>
    onEv((d) => {
      if (!isCurrentChatEvent(d, ui.currentChatId)) return;
      handler(d);
    });
  // Named events only — the server sends `event: <kind>` frames (onmessage never fires).
  src.addEventListener("llm_usage", onChatEv((d) => {
    const u = d as { prompt_tokens?: number; completion_tokens?: number };
    if (typeof u.prompt_tokens === "number") {
      const used = u.prompt_tokens + (u.completion_tokens ?? 0);
      const before = currentActivity();
      ui.activity = { ...before, budgetUsed: (before.budgetUsed ?? 0) + used } as ActivityState;
      ui.statusTok = currentActivity().budgetUsed ?? used;
    }
  }));
  src.addEventListener("ctx_state", onChatEv((d) => {
    const c = d as { used?: number; total?: number };
    if (typeof c.used === "number" && typeof c.total === "number" && c.total > 0)
      ui.statusContextPct = c.used / c.total;
    ui.activity = { ...ui.activity, used: c.used ?? ui.activity.used ?? 0 };
  }));
  src.addEventListener("command_result", onEv((d) => {
    // Deferred replies belong to their original request, not whichever chat is
    // selected when the background execution finishes.
    receiveDeferredCommandResult(d);
  }));
  src.addEventListener("turn_start", onChatEv(() => {
    ui.activity = { ...currentActivity(), step: 0, phase: "", working: true, budgetUsed: 0 } as ActivityState;
    ui.statusTok = 0;
    ui.lastRunEnd = { checks: [] } as PanelRunEnd;
    ui.panelGen++;
  }));
  src.addEventListener("turn_done", onChatEv((d) => {
    const tokens = (d as { tokens?: number[] }).tokens;
    const exactUsed = Array.isArray(tokens) && tokens.length >= 2 ? tokens[0]! + tokens[1]! : undefined;
    ui.activity = { ...currentActivity(), working: false,
      ...(exactUsed === undefined ? {} : { budgetUsed: exactUsed }) } as ActivityState;
    if (exactUsed !== undefined) ui.statusTok = exactUsed;
    const c = d as { cost?: number };
    if (typeof c.cost === "number" && c.cost > 0) ui.statusCost = c.cost;
    ui.lastRunEnd = {
      ...(ui.lastRunEnd as PanelRunEnd | null ?? {}),
      receipt: (d as { receipt?: string }).receipt,
      proof: (d as { proof?: unknown }).proof,
      missing: (d as { missing?: string[] }).missing ?? [],
    };
    const missing = (d as { missing?: string[] }).missing ?? [];
    const proof = (d as { proof?: unknown }).proof;
    if (missing.length) updateCheck("claim", "differs", missing.join(", "));
    else if (proof) {
      const status = typeof proof === "string" ? proof
        : String((proof as { status?: unknown }).status ?? "");
      updateCheck("claim", /verified|proven|passed|match/i.test(status) ? "matches" : "differs");
    }
    ui.panelGen++;
  }));
  src.addEventListener("llm_start", onChatEv((d) => {
    const step = (d as { step?: number }).step;
    ui.activity = { ...ui.activity, step: step ?? ui.activity.step, working: true };
  }));
  src.addEventListener("phase", onChatEv((d) => {
    const phase = (d as { name?: string; detail?: string });
    ui.activity = { ...ui.activity, phase: phase.name ?? "" };
    if (phase.name === "proof") {
      const status = /fail|missing|unverified|differ/i.test(phase.detail ?? "") ? "differs" : "matches";
      updateCheck("claim", status, phase.detail ?? "");
    }
  }));
  src.addEventListener("reviewer_ran", onChatEv((d) => {
    const review = d as { recommend?: string };
    updateCheck("reviewer", "ran", review.recommend ?? "");
  }));
  src.addEventListener("reviewer_error", onChatEv((d) => {
    updateCheck("reviewer", "error", String((d as { error?: unknown }).error ?? ""));
  }));
  src.addEventListener("intent_drift", onChatEv((d) => {
    updateCheck("intent", "differs", String((d as { first?: unknown }).first ?? ""));
  }));
  src.addEventListener("referee_done", onChatEv((d) => {
    const result = d as { status?: string; score?: number; detail?: string };
    updateCheck("referee", result.status ?? "completed", result.detail ??
      (typeof result.score === "number" ? `score ${result.score}` : ""));
  }));
  src.addEventListener("result_recorded", onChatEv(() => { ui.panelGen++; }));
  src.addEventListener("tool_start", onChatEv((d) => {
    const tool = d as { tool?: string; args?: { kind?: string; cmd?: string; command?: string } };
    if (tool.tool === "run_checks") {
      updateCheck("tests", "running", "", tool.args?.command ?? tool.args?.cmd ?? `run_checks ${tool.args?.kind ?? "test"}`);
    }
    ui.panelGen++;
  }));
  src.addEventListener("tool_done", onChatEv((d) => {
    const tool = d as { tool?: string; status?: string; result?: string;
      args?: { kind?: string; cmd?: string; command?: string } };
    if (tool.tool === "run_checks") {
      let result: { ran?: boolean; ok?: boolean; command?: string; why?: string; unchanged?: string } = {};
      try { result = JSON.parse(tool.result ?? "{}"); } catch { /* native error text stays visible below */ }
      const passed = result.ran !== false && result.ok === true && tool.status === "ok";
      updateCheck("tests", passed ? "pass" : "fail",
        result.why ?? result.unchanged ?? (passed ? "" : String(tool.result ?? "").slice(0, 240)),
        result.command ?? tool.args?.command ?? tool.args?.cmd ?? `run_checks ${tool.args?.kind ?? "test"}`);
    }
    ui.panelGen++;
  }));
  src.addEventListener("request_open", onChatEv(() => { ui.panelGen++; }));
  // The same nudges the terminal gives when you look away: Aura waits for an
  // answer (in any chat), or a longer task ended. The chat already shows both,
  // so nothing is added to the notices.
  src.addEventListener("request_open", onEv((d) => {
    const text = d.kind === "approval" ? "Aura is waiting for your approval"
      : d.kind === "secret" ? "Aura needs a token" : "Aura has a question";
    void nudge("approval_needed", text);
  }));
  src.addEventListener("turn_done", onEv((d) => {
    const end = d as { secs?: number; ok?: boolean; stopped?: boolean };
    if ((end.secs ?? 0) <= 20 || end.stopped) return;
    void nudge("run_ended", end.ok === false ? "Aura stopped before finishing" : "Aura finished");
  }));
  src.addEventListener("request_closed", onChatEv(() => { ui.panelGen++; }));
  src.addEventListener("engine_lost", () => { ui.engine = "stopped"; });
  src.addEventListener("chat_meta", onEv(() => { void onChatsChanged(); }));
  for (const kind of ["turn_start", "turn_done", "request_open", "request_closed", "chat_meta"])
    src.addEventListener(kind, () => { ui.chatsGen++; });
  src.addEventListener("chat_meta", onChatEv((d) => {
    const budget = (d as { settings?: { budget?: { token_ceiling?: number | null } } }).settings?.budget;
    if (budget && ("token_ceiling" in budget)) {
      ui.activity = { ...currentActivity(), budgetCeiling: budget.token_ceiling ?? undefined } as ActivityState;
    }
    ui.panelGen++;
  }));
  type NoticeTier = "push" | "digest" | "silent";
  type TierNotice = { id: string; text: string; level: string; tier?: NoticeTier; count?: number; texts?: string[] };
  async function noticeTier(kind: string): Promise<NoticeTier> {
    try {
      const response = await fetchApi(`/api/v1/notify/tier?kind=${encodeURIComponent(kind)}`,
        { headers: { "X-Aura-App": "1" } });
      if (!response.ok) return "silent";
      const data = await response.json();
      return data?.tier === "push" || data?.tier === "digest" || data?.tier === "silent"
        ? data.tier : "silent";
    } catch { return "silent"; }
  }
  function appendTierNotice(n: { text: string; level: string }, tier: NoticeTier) {
    const notices = ui.notices as TierNotice[];
    if (tier === "digest") {
      const previous = notices.at(-1);
      if (previous?.tier === "digest") {
        const texts = [...(previous.texts ?? [previous.text.replace(/^Digest(?: — \d+ updates)?: /, "")]), n.text];
        previous.count = texts.length;
        previous.texts = texts;
        previous.text = `Digest — ${texts.length} updates: ${texts.join(" · ")}`;
        ui.notices = [...notices];
        return;
      }
      ui.notices = [...notices, { id: `n${Date.now()}${Math.random()}`,
        text: `Digest: ${n.text}`, level: "digest", tier, count: 1, texts: [n.text] }].slice(-8);
      return;
    }
    ui.notices = [...notices, { id: `n${Date.now()}${Math.random()}`,
      text: n.text, level: n.level, tier }].slice(-8);
  }
  async function dispatchNotice(n: { text: string; level: string; kind: string }) {
    const tier = await noticeTier(n.kind);
    if (!active) return;
    appendTierNotice(n, tier);
    push(tier, n.text, n.kind);
  }
  // Push only when the window is hidden; the visible card asks before permission.
  function push(tier: NoticeTier, text: string, kind = "") {
    if (ui.notify === "off" || (ui.notify === "questions" && kind !== "approval_needed")) return;
    if (tier !== "push" || typeof Notification === "undefined" || !document.hidden) return;
    if (Notification.permission === "granted") {
      try { new Notification("Aura", { body: text }); } catch { /* deny race */ }
    } else if (Notification.permission === "default") {
      ui.notifyAskOpen = true;
    }
  }
  async function nudge(kind: string, text: string) {
    if (!document.hidden) return;
    const tier = await noticeTier(kind);
    if (active) push(tier, text, kind);
  }
  src.addEventListener("notice", onEv((d) => {
    const n = d as { text?: string; level?: string; kind?: string; notice_kind?: string };
    if (!n.text) return;
    n.text = n.text.split(" · undo: /persona")[0]!;     // The chat shows its Undo button
    if (!n.kind && !n.notice_kind) {
      // Legacy notices carry no engine kind to classify; dashboard-only is the honest tier.
      const notice = { id: `n${Date.now()}${Math.random()}`, text: n.text,
        level: n.level ?? "info", tier: "silent" } as TierNotice;
      ui.notices = [...ui.notices, notice].slice(-8);
      return;
    }
    const notice = { text: n.text, level: n.level ?? "info", kind: n.kind || n.notice_kind || "fyi" };
    noticeQueue = noticeQueue.then(() => dispatchNotice(notice)).catch(() => undefined);
  }));
  const onLineFlip = (e: Event) => { ui.offline = e.type === "offline"; };
  window.addEventListener("online", onLineFlip);
  window.addEventListener("offline", onLineFlip);
  return () => {
    active = false;
    src.close();
    window.removeEventListener("online", onLineFlip);
    window.removeEventListener("offline", onLineFlip);
  };
}
