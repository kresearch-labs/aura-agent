<!-- Views.svelte — the five rail views: chats grouping (B.14), projects+notebook (B.15),
     library five tabs (B.16), scheduled (B.17), agents (B.18). Team state reuses the panel's
     team/status.
-->

<script lang="ts">
import { comboWords } from "../lib/keys";
import { LIB_TAB_WORDS, NOTE_WORDS, fieldWords, jobWords } from "../lib/words";
import { freshWhen, scheduleOf, type When } from "../lib/when";
import JobRow, { type Job } from "./JobRow.svelte";
import WhenPicker from "./WhenPicker.svelte";
import { ask } from "../lib/ask";
import { fetchApi } from "../lib/api";
import { onMount, tick, untrack } from "svelte";
import { ui } from "../lib/state.svelte";
import { nav, newChat } from "../lib/router";
import LibrarySkills from "./LibrarySkills.svelte";
import LibraryApps from "./LibraryApps.svelte";
import Switch from "../shell/Switch.svelte";
import { teamAgainMs, teamState } from "../lib/team";
import { filterChats, parseSearch } from "../lib/searchParse";

type Chat = { id: string; title: string; outcome?: string; updated: number; project?: string; files?: string[]; pinned?: boolean; archived?: boolean; deleted?: boolean; deleted_ts?: number; days_left?: number };
let { view = "chats", part = "", pane = "a" }: { view?: string; part?: string; pane?: "a" | "b" } = $props();

let chats = $state<Chat[]>([]);
let projects = $state<any[]>([]);
let memory = $state<any[]>([]);
let notebook = $state<any>({});
let skills = $state<any[]>([]);
let mcpAdded = $state<any[]>([]);
let mcpPopular = $state<any[]>([]);
let toolGroups = $state<any[]>([]);
let toolsEditable = $state(false);
let toolsAutoPark = $state(false);
let commands = $state<any[]>([]);
let hooks = $state<any[]>([]);
let asideSkills = $state<string[]>([]);
let curatorNote = $state("");
let jobs = $state<Job[]>([]);
let blueprints = $state<any[]>([]);
let runner = $state<{ running: boolean; note: string; can_start?: boolean; kind?: string } | null>(null);
let runnerConfirm = $state(false);
let runnerResult = $state<any>(null);
let runnerPending = $state(false);
let agents = $state<any[]>([]);
let team = $state<any>({});
let teamStatus = $state<"loading" | "ready" | "unavailable">("loading");
let readErrors = $state<Record<string, string>>({});
let confirmed = $state<Record<string, boolean>>({});
let mutationError = $state("");
let toolsNote = $state("");
let search = $state("");
let libTab = $state<"skills" | "mcp" | "tools" | "commands" | "hooks" | "keys">("skills");
let jobText = $state("");
let jobWhen = $state<When>(freshWhen());
let jobsElsewhere = $state(0);
let runnerOff = $state(false);         // the confirm card for turning the jobs off
let jobPreview = $state<any>(null);
let jobPreviewPending = $state(false);
let jobPending = $state(false);
let scheduleError = $state("");
let bpSelected = $state<any | null>(null);
let bpForm = $state<Record<string, string>>({});
let dispatchText = $state("");
let dispatchPending = $state(false);
let dispatchPreview = $state<{ tasks: { task: string; name?: string }[] } | null>(null);
let elapsedNow = $state(Date.now());
let steerOpen = $state<string | null>(null);
let steerDrafts = $state<Record<string, string>>({});
let steerResults = $state<Record<string, string>>({});
let steerPending = $state<Record<string, boolean>>({});
let memTierFilter = $state("");
let ruleText = $state("");
let forgetMemory = $state<any | null>(null);
let renameId = $state<string | null>(null);
let renameText = $state("");
let libraryCard = $state<{ title: string; detail: string; run: () => Promise<any> } | null>(null);
let libraryCardPending = $state(false);
// sign with your key: the Keys pane
let keyList = $state<any[]>([]);
let keyStoredIn = $state("");
let makeName = $state("");
let signPack = $state("");
let signKey = $state("");
let keyCard = $state<any | null>(null);     // the confirm card
let keyResult = $state<any | null>(null);
let keyPending = $state(false);
// per-tool depth on the tools tab
let openTools = $state("");
// a collected child's result card
let collected = $state<any | null>(null);

const HOOK_WORDS: Record<string, string> = {
  tool_start: "Before each step", tool_done: "After each step", compact: "When a long chat is summarised",
};
const LIB_TABS = ["skills", "mcp", "tools", "commands", "hooks", "keys"] as const;
// Most people need skills and connected apps; the rest is one click away.
const LIB_DEV_TABS: readonly string[] = ["tools", "commands", "hooks", "keys"];
let libDevOpen = $state(false);
const libDevShown = $derived(libDevOpen || LIB_DEV_TABS.includes(libTab));
const libTabsShown = $derived(LIB_TABS.filter((t) => libDevShown || !LIB_DEV_TABS.includes(t)));
$effect(() => {
  if (view === "library" && LIB_TABS.includes(part as typeof libTab)) {
    libTab = part as typeof libTab;
  }
});
function selectLibraryTab(next: typeof libTab) {
  libTab = next;
  mutationError = "";
  libraryCard = null;
  ui.routePart = next;
  nav("library", next);
}
const libraryPanelId = $derived(`${pane}-library-panel`);
function libraryTabDomId(tab: typeof libTab) {
  return `${pane}-library-tab-${tab}`;
}
async function libraryCompositeKey(e: KeyboardEvent, tab: typeof libTab) {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
  e.preventDefault();
  const tabs = libTabsShown;
  const current = tabs.indexOf(tab);
  const next = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1
    : (current + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
  const nextTab = tabs[next]!;
  selectLibraryTab(nextTab);
  await tick();
  document.getElementById(libraryTabDomId(nextTab))?.focus();
}

type ReadResult =
  | { ok: true; data: any }
  | { ok: false; error: string };

async function jget(url: string, chatId = ""): Promise<ReadResult> {
  try {
    const r = await fetchApi(url, { headers: { "X-Aura-App": "1",
      ...(chatId ? { "X-Aura-Chat-ID": chatId } : {}) } });
    const data = await r.json().catch(() => null);
    if (!r.ok) return { ok: false, error: data?.error || `read failed (HTTP ${r.status})` };
    if (data == null || typeof data !== "object") return { ok: false, error: "read returned an invalid response" };
    return { ok: true, data };
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : "read failed" };
  }
}
async function jpost(url: string, body: any, preview = false, chatId = ""): Promise<any> {
  const requestedView = view;
  try {
    const r = await fetchApi(url, { method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json",
        ...(preview ? { "X-Aura-Preview": "1" } : {}),
        ...(chatId ? { "X-Aura-Chat-ID": chatId } : {}) },
      body: JSON.stringify(body) });
    const data = await r.json().catch(() => null);
    const out = r.ok ? (data ?? { ok: false, error: "the operation returned an invalid response" })
      : { ok: false, ...(data ?? {}), error: data?.error || `operation failed (HTTP ${r.status})` };
    if (!preview && out?.ok === false && requestedView === view)
      mutationError = out.error || "the operation was rejected";
    return out;
  } catch (error) {
    const out = { ok: false, error: error instanceof Error ? error.message : "operation failed" };
    if (requestedView === view) mutationError = out.error;
    return out;
  }
}

let loadGeneration = 0;
let renderedLibraryChat: string | undefined;
function recordReadErrors(targetView: string, rows: [string, ReadResult][]) {
  const failed = rows.filter(([, result]) => !result.ok)
    .map(([label, result]) => `${label}: ${result.ok ? "" : result.error}`);
  readErrors[targetView] = failed.join(" · ");
}
// The Team page keeps itself up to date (only for someone who has a team).
const teamNow = $derived(teamState(team));
const stateWords: Record<string, string> = { checking: "checking…", online: "online", offline: "can't reach its server" };
$effect(() => {
  if (view !== "team" || teamStatus !== "ready" || teamNow === "none") return;
  const again = setTimeout(() => { void load(); }, askedAgain ? 1500 : teamAgainMs(team));
  askedAgain = false;
  return () => clearTimeout(again);
});
let askedAgain = false;             // Refresh was pressed: its answer is a moment away
function setUpTeam() { ui.sendNext = "set up Teams"; newChat(); }

async function load(fresh = false) {
  const generation = ++loadGeneration;
  const requestedView = view;
  const requestedChat = requestedView === "library" ? ui.currentChatId : "";
  if (requestedView === "library" && renderedLibraryChat !== requestedChat) {
    renderedLibraryChat = requestedChat;
    toolGroups = [];
    toolsEditable = false;
    toolsNote = requestedChat ? "Loading the selected chat's tool state…" : "";
  }
  const current = () => generation === loadGeneration && requestedView === view
    && (requestedView !== "library" || requestedChat === ui.currentChatId);
  if (requestedView === "chats") {
    const d = await jget("/api/v1/chats?trash=1&archived=1");
    if (!current()) return;
    recordReadErrors(requestedView, [["chats", d]]);
    if (d.ok) { chats = d.data.chats ?? []; confirmed.chats = true; }
    return;
  }
  if (requestedView === "projects") {
    const [pj, mem, nb] = await Promise.all([jget("/api/v1/projects"), jget("/api/v1/memory"), jget("/api/v1/notebook")]);
    if (!current()) return;
    recordReadErrors(requestedView, [["projects", pj], ["memory", mem], ["notebook", nb]]);
    if (pj.ok) { projects = pj.data.projects ?? []; confirmed.projects = true; }
    if (mem.ok) { memory = mem.data.entries ?? []; confirmed.memory = true; }
    if (nb.ok) { notebook = nb.data; confirmed.notebook = true; }
    return;
  }
  if (requestedView === "library") {
    const [sk, mc, tg, cm, hk, ky] = await Promise.all([
      jget("/api/v1/library/skills"), jget("/api/v1/library/mcp"),
      jget("/api/v1/library/tools", requestedChat), jget("/api/v1/library/commands"),
      jget("/api/v1/library/hooks"), jget("/api/v1/library/keys")]);
    if (!current()) return;
    recordReadErrors(requestedView, [["skills", sk], ["connected apps", mc], ["tools", tg],
      ["commands", cm], ["hooks", hk], ["keys", ky]]);
    if (sk.ok) {
      skills = sk.data.skills ?? []; asideSkills = sk.data.aside ?? [];
      curatorNote = sk.data.status ?? "";
      confirmed.skills = true;
    }
    if (mc.ok) { mcpAdded = mc.data.added ?? []; mcpPopular = mc.data.popular ?? []; confirmed.mcp = true; }
    if (tg.ok) {
      const bound = !requestedChat || tg.data.chat_id === requestedChat;
      toolGroups = bound ? (tg.data.groups ?? []) : [];
      toolsEditable = Boolean(requestedChat && bound && tg.data.editable === true);
      toolsAutoPark = tg.data.park === true;
      toolsNote = !requestedChat
        ? "Open a chat to switch tools on or off. Here you can only look."
        : !bound ? "The tool response did not identify the selected chat; changes are disabled."
          : toolsEditable ? "" : (tg.data.note || "Tool changes are unavailable for this chat.");
    } else if (requestedChat) {
      toolsEditable = false;
      toolsNote = `Tool changes are unavailable: ${tg.error}`;
    }
    if (cm.ok) { commands = cm.data.commands ?? []; confirmed.commands = true; }
    if (hk.ok) { hooks = hk.data.hooks ?? []; confirmed.hooks = true; }
    if (ky.ok) { keyList = ky.data.keys ?? []; keyStoredIn = ky.data.stored_in ?? ""; confirmed.keys = true; }
    return;
  }
  if (requestedView === "jobs") {
    const [jb, bp, rn] = await Promise.all([jget("/api/v1/jobs"), jget("/api/v1/jobs/blueprints"), jget("/api/v1/jobs/runner")]);
    if (!current()) return;
    recordReadErrors(requestedView, [["jobs", jb], ["blueprints", bp], ["runner", rn]]);
    if (jb.ok) { jobs = jb.data.jobs ?? []; jobsElsewhere = jb.data.elsewhere ?? 0; confirmed.jobs = true; }
    if (bp.ok) { blueprints = bp.data.blueprints ?? []; confirmed.blueprints = true; }
    if (rn.ok) runner = rn.data;
    return;
  }
  if (requestedView === "agents") {
    const d = await jget("/api/v1/agents");
    if (!current()) return;
    recordReadErrors(requestedView, [["agents", d]]);
    if (d.ok) { agents = d.data.list ?? []; confirmed.agents = true; }
    return;
  }
  if (requestedView === "team") {
    teamStatus = teamStatus === "ready" ? "ready" : "loading";
    const d = await jget(`/api/v1/team/status${fresh ? "?fresh=1" : ""}`);
    if (!current()) return;
    recordReadErrors(requestedView, [["Team status", d]]);
    if (d.ok) {
      team = d.data.team ?? {};
      teamStatus = d.data.team && !team.note ? "ready" : "unavailable";
    } else if (teamStatus !== "ready") teamStatus = "unavailable";
    else team = { ...team };          // keep what was known, and look again
  }
}
$effect(() => { const watchedView = view; const watchedChat = view === "library" ? ui.currentChatId : "";
  void watchedView; void watchedChat; untrack(() => { void load(); }); });
onMount(() => {
  const timer = window.setInterval(() => { elapsedNow = Date.now(); }, 1000);
  return () => window.clearInterval(timer);
});

// Both pages keep themselves up to date: often while something runs.
const liveView = $derived(view === "jobs" || view === "agents");
const liveBusy = $derived(view === "jobs" ? jobs.some((j) => j.running) : agents.some((a) => a.status === "running"));
$effect(() => {
  if (!liveView) return;
  const watched = view;
  const timer = setInterval(() => { if (!document.hidden) void lookAgain(watched); }, liveBusy ? 3000 : 10_000);
  return () => clearInterval(timer);
});
async function lookAgain(watched: string) {
  const generation = loadGeneration;
  const [list, rn] = await Promise.all([jget(`/api/v1/${watched}`),
    watched === "jobs" ? jget("/api/v1/jobs/runner") : null]);
  if (view !== watched || generation !== loadGeneration || !list.ok) return;
  if (watched === "agents") { agents = list.data.list ?? []; return; }
  jobs = list.data.jobs ?? [];
  jobsElsewhere = list.data.elsewhere ?? 0;
  if (rn?.ok) runner = rn.data;
}
const agentWords: Record<string, string> = { running: "Working", done: "Finished", failed: "Failed", stopped: "Stopped" };
async function clearAgents() {
  const result = await jpost("/api/v1/agents/clear", {});
  if (result?.ok) { collected = null; await load(); }
}

function elapsedLabel(started: unknown, finished?: unknown): string {
  if (typeof started !== "number" || !Number.isFinite(started)) return "elapsed not recorded";
  const until = typeof finished === "number" && Number.isFinite(finished) ? finished : elapsedNow / 1000;
  const seconds = Math.max(0, Math.floor(until - started));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  return hours ? `${hours}h ${minutes}m ${rest}s` : minutes ? `${minutes}m ${rest}s` : `${rest}s`;
}

const searched = $derived.by(() => filterChats(chats, search));

const groups = $derived.by(() => {
  const day = 86400, now = Date.now() / 1000;
  const out: Record<string, Chat[]> = { Pinned: [], Today: [], "This week": [], Older: [], Archived: [] };
  for (const c of searched) {
    if (c.deleted) continue;
    if (c.archived) { out.Archived.push(c); continue; }
    if (c.pinned) { out.Pinned.push(c); continue; }
    if (now - c.updated < day) out.Today.push(c);
    else if (now - c.updated < 7 * day) out["This week"].push(c);
    else out.Older.push(c);
  }
  return out;
});
const trashed = $derived(searched.filter((c) => c.deleted || (c as any).trash));

function openChat(id: string) {
  ui.currentChatId = id;
  const t = chats.find((c) => c.id === id);
  ui.currentChatTitle = t?.title ?? "";
  window.location.hash = `#/chats/${id}`;
  ui.rail = "chats";
}

async function chatAction(id: string, action: string, body: any = {}) {
  const result = await jpost(`/api/v1/chats/${id}/${action}`, body);
  if (result?.ok) await load();
}

async function editRule(op: "add" | "remove", text: string) {
  const clean = text.trim();
  if (!clean) return;
  mutationError = "";
  const result = await jpost("/api/v1/notebook/rules", { op, text: clean });
  if (!result?.ok) return;
  if (op === "add" && ruleText.trim() === clean) ruleText = "";
  await load();
}

async function confirmMemoryForget() {
  const target = forgetMemory;
  if (!target) return;
  mutationError = "";
  const result = await jpost("/api/v1/memory/forget", { match: target.text.slice(0, 40) });
  if (!result?.ok) return;
  if (forgetMemory === target) forgetMemory = null;
  await load();
}

async function previewJob() {
  const submittedText = jobText;
  const submittedWhen = JSON.stringify(jobWhen);
  if (!submittedText.trim() || jobPreviewPending) return;
  scheduleError = "";
  const schedule = jobWhen.kind === "words" ? null : scheduleOf(jobWhen);
  if (!schedule && jobWhen.kind !== "words") { scheduleError = "Choose when it should run."; return; }
  jobPreviewPending = true;
  const body = schedule ? { text: submittedText, schedule } : { text: submittedText };
  try {
    const d = await jpost("/api/v1/jobs", body, true);
    if (jobText !== submittedText || JSON.stringify(jobWhen) !== submittedWhen) return;
    if (d?.preview) jobPreview = { kind: "job", url: "/api/v1/jobs", body, ...d };
    else {
      scheduleError = d?.error || "could not preview this schedule";
      // The words didn't say when: the choices are right there to answer with
      if (d?.ask_when) {
        jobWhen = freshWhen("day");
        scheduleError = "Aura isn't sure when that should run. Choose the time here, then press Preview again.";
      }
    }
  } finally {
    jobPreviewPending = false;
  }
}
function chooseBlueprint(bp: any) {
  bpSelected = bp;
  bpForm = Object.fromEntries(Object.entries(bp.fields ?? {}).map(([k, v]) => [k, String(v ?? "")]));
  scheduleError = "";
}
async function previewBlueprint() {
  const selected = bpSelected;
  if (!selected || jobPreviewPending) return;
  jobPreviewPending = true;
  scheduleError = "";
  const body = { name: selected.name, values: { ...bpForm } };
  const submittedValues = JSON.stringify(body.values);
  try {
    const d = await jpost("/api/v1/jobs/blueprints", body, true);
    if (bpSelected !== selected || JSON.stringify(bpForm) !== submittedValues) return;
    if (d?.preview) jobPreview = { kind: "blueprint", url: "/api/v1/jobs/blueprints", body, ...d };
    else scheduleError = d?.error || "could not preview this blueprint";
  } finally {
    jobPreviewPending = false;
  }
}
async function confirmJob() {
  const pending = jobPreview;
  if (!pending || jobPending) return;
  jobPending = true;
  scheduleError = "";
  mutationError = "";
  try {
    const made = await jpost(pending.url, pending.body);
    if (jobPreview === pending) {
      if (!made?.ok) { scheduleError = made?.error || "the job was not created"; return; }
      jobPreview = null;
      scheduleError = "";
      if (pending.kind === "job" && jobText === pending.body.text) { jobText = ""; jobWhen = freshWhen(); }
    }
    if (made?.ok) { if (pending.kind === "blueprint") bpSelected = null; await load(); }
  } finally {
    jobPending = false;
  }
}
async function stopRunner() {
  if (!runnerOff || runnerPending) return;
  runnerPending = true;
  runnerResult = null;
  mutationError = "";
  try {
    const result = await jpost("/api/v1/jobs/runner", { op: "stop" });
    runnerResult = result?.ok ? { ok: true, notes: ["Scheduled jobs are off."] } : result;
    if (result?.ok) { runnerOff = false; await load(); }
  } finally {
    runnerPending = false;
  }
}
async function startRunner() {
  if (!runnerConfirm || runnerPending) return;
  runnerPending = true;
  runnerResult = null;
  mutationError = "";
  try {
    const result = await jpost("/api/v1/jobs/runner", { op: "start" });
    runnerResult = result;
    if (result?.ok) {
      runnerConfirm = false;
      await load();
    }
  } finally {
    runnerPending = false;
  }
}
async function dispatch() {
  if (dispatchPending) return;
  const original = dispatchText;
  const tasks = original.split(/\r?\n/)
    .map((line) => line.trim()).filter(Boolean).map((task) => ({ task }));
  if (!tasks.length) return;
  dispatchPending = true;
  mutationError = "";
  try {
    const result = await jpost("/api/v1/agents/dispatch", { tasks, preview: true, confirm: false });
    if (result?.preview && dispatchText === original) {
      dispatchPreview = { tasks: result.tasks ?? tasks };
    }
  } finally {
    dispatchPending = false;
  }
}
async function confirmDispatch() {
  const pending = dispatchPreview;
  if (!pending || dispatchPending) return;
  dispatchPending = true;
  mutationError = "";
  const original = dispatchText;
  try {
    const result = await jpost("/api/v1/agents/dispatch", { tasks: pending.tasks, confirm: true });
    if (!result?.ok) return;
    if (dispatchPreview === pending) dispatchPreview = null;
    if (dispatchText === original) dispatchText = "";
    await load();
  } finally {
    dispatchPending = false;
  }
}

function reviewLibraryAction(title: string, detail: string, run: () => Promise<any>) {
  if (!libraryCardPending) libraryCard = { title, detail, run };
}
async function confirmLibraryAction() {
  const card = libraryCard;
  if (!card || libraryCardPending) return;
  libraryCardPending = true;
  mutationError = "";
  try {
    const result = await card.run();
    if (result?.ok && libraryCard === card) libraryCard = null;
    if (result?.ok) await load();
  } finally {
    libraryCardPending = false;
  }
}
function reviewAutomaticParking() {
  const next = !toolsAutoPark;
  reviewLibraryAction(`${next ? "Put unused tools away" : "Keep unused tools"} in long chats?`,
    "This is used when a long chat is summarised. Tools already put away stay as they are.",
    async () => jpost("/api/v1/options", { key: "tools.park", value: next ? "on" : "off" }));
}
function reviewCommandOpen(command: any) {
  reviewLibraryAction(`Open ${command.name}?`,
    `${command.file || "Its file"} opens in the program you use for such files.`,
    async () => jpost("/api/v1/library/commands/open", { name: command.name }));
}
function reviewStandingOpen() {
  reviewLibraryAction("Open AGENTS.md?",
    "The selected workspace's standing instructions open through the host. No path is sent to Aura.",
    async () => jpost("/api/v1/notebook/standing/open", {}));
}
// the Keys pane's confirm-card actions
async function makeKey() {
  const card = keyCard;
  if (!card || keyPending) return;
  keyPending = true;
  mutationError = "";
  try {
    const result = await jpost("/api/v1/library/keys/make", { name: card.name });
    keyResult = result;
    if (result?.ok && keyCard === card) { keyCard = null; await load(); }
  } finally { keyPending = false; }
}
async function signWithKey() {
  const card = keyCard;
  if (!card || keyPending) return;
  keyPending = true;
  mutationError = "";
  try {
    const result = await jpost("/api/v1/library/keys/sign", { name: card.name, pack: card.pack });
    keyResult = result;
    if (result?.ok && keyCard === card) { keyCard = null; await load(); }
  } finally { keyPending = false; }
}
async function toolGroup(group: string, on: boolean) {
  const chatId = ui.currentChatId;
  if (!chatId) return;
  const result = await jpost("/api/v1/library/tools", { group, on }, false, chatId);
  if (result?.ok && chatId === ui.currentChatId) await load();
}
// park (or unpark) one tool on the tools tab
async function parkTool(tool: string, park: boolean) {
  const chatId = ui.currentChatId;
  if (!toolsEditable || !chatId) return;
  const result = await jpost("/api/v1/library/tools/park", { tool, park }, false, chatId);
  if (result?.ok && chatId === ui.currentChatId) await load();
}
async function hookToggle(ev: string, on: boolean) {
  const result = await jpost("/api/v1/library/hooks/toggle", { name: ev, on });
  if (result?.ok) await load();
}
async function agentStop(a: any) {
  const result = await jpost(`/api/v1/agents/${a.id}/stop`, {});
  if (result?.ok) await load();
}
async function agentCollect(a: any) {
  const result = await jpost(`/api/v1/agents/${a.id}/collect`, {});
  collected = result ? { ...result, task: a.task } : result;
  if (result?.ok) await load();
}
async function agentSteer(a: any) {
  const id = a.id;
  const text = steerDrafts[id] ?? "";
  if (steerPending[id]) return;
  if (!text.trim()) {
    steerResults[id] = "Write what to tell it first.";
    return;
  }
  steerPending[id] = true;
  mutationError = "";
  try {
    const result = await jpost(`/api/v1/agents/${id}/steer`, { text });
    if (result?.ok && result.queued) {
      steerResults[id] = result.note || "Told. It reads this before its next step.";
      if (steerDrafts[id] === text) steerDrafts[id] = "";
    } else {
      steerResults[id] = result?.error
        ? `It wasn't told: ${result.error}`
        : "It wasn't told.";
    }
  } finally {
    steerPending[id] = false;
  }
}
function openChildChat(id: string) {
  ui.currentChatId = id;
  ui.currentChatTitle = "";
  window.location.hash = `#/chats/${id}`;
  ui.rail = "chats";
}
</script>

{#if ["team", "library", "agents", "jobs"].includes(view)}
  <div class="viewtools">
    <button class="mx" aria-label={`refresh ${view}`} onclick={() => { askedAgain = view === "team"; void load(true); }}>Refresh</button>
  </div>
{/if}
{#if readErrors[view]}
  <div class="readfault sm warn" role="alert">
    Could not refresh {view}: {readErrors[view]}. Existing content is retained when available;
    unavailable sections are not confirmed empty.
  </div>
{/if}
{#if mutationError}<div class="sm warn readfault" role="alert">{mutationError}</div>{/if}
{#if libraryCard}
  <div class="card" role="alertdialog" aria-label={view === "library" ? "confirm library action" : "confirm project action"}>
    <div class="ct">{libraryCard.title}</div>
    <div class="sm pre">{libraryCard.detail}</div>
    <div class="row">
      <button class="accb" onclick={confirmLibraryAction} disabled={libraryCardPending}>Yes — continue</button>
      <button class="dis" onclick={() => libraryCard = null} disabled={libraryCardPending}>Not now</button>
    </div>
  </div>
{/if}

{#if view === "chats"}
  <div class="views">
    <input class="search mono" bind:value={search} placeholder="search: after:7d, outcome:proven…" aria-label="search chats" />
    {#each Object.entries(groups) as [g, rows]}
      {#if rows.length}
        <div class="ghead">{g}</div>
        {#each rows as c}
          <div class="crow">
            <button class="copen" onclick={() => openChat(c.id)}>
              <span class="ct">{c.title || "untitled"}</span>
              {#if c.outcome}<span class="obadge mono">{c.outcome}</span>{/if}
            </button>
            <button class="mx" title="rename" onclick={(e) => { e.stopPropagation(); renameId = c.id; renameText = c.title; }}>✎</button>
            <button class="mx" title="fork" onclick={(e) => { e.stopPropagation(); chatAction(c.id, "fork", { seq: 0 }); }}>⑂</button>
            <button class="mx" title="export Markdown" aria-label="export Markdown" onclick={(e) => { e.stopPropagation(); chatAction(c.id, "export", { format: "md" }); }}>MD</button>
            <button class="mx" title="export JSONL" aria-label="export JSONL" onclick={(e) => { e.stopPropagation(); chatAction(c.id, "export", { format: "jsonl" }); }}>JSONL</button>
            <button class="mx" title={c.archived ? "unarchive" : "archive"} onclick={(e) => { e.stopPropagation(); chatAction(c.id, "archive", { on: !c.archived }); }}>▢</button>
            <button class="mx" title="delete to trash" onclick={(e) => { e.stopPropagation(); chatAction(c.id, "delete"); }}>✕</button>
          </div>
        {/each}
      {/if}
    {/each}
    {#if renameId}
      <form class="search" onsubmit={(e) => { e.preventDefault();
        if (renameText.trim()) void chatAction(renameId!, "rename", { title: renameText.trim() });
        renameId = null; }}>
        <input class="search mono" bind:value={renameText} aria-label="rename chat" />
        <button class="mx">save</button>
      </form>
    {/if}
    {#if trashed.length}
      <div class="ghead">Trash</div>
      {#each trashed as c}
        <button class="crow" onclick={() => { void chatAction(c.id, "restore"); }}>
          <span class="ct">{c.title || "untitled"} — restore{#if c.days_left != null} · {c.days_left} days left{/if}</span>
        </button>
      {/each}
    {/if}
    {#if confirmed.chats && search.trim() && !searched.length}
      <div class="empty">No chats match this search</div>
    {:else if confirmed.chats && !chats.length}
      <div class="empty">Start your first chat — {comboWords("Ctrl+N")}</div>
    {/if}
  </div>

{:else if view === "projects"}
  <div class="views">
    {#each projects.filter((p) => p.here) as p}
      <h1>{p.name || String(p.folder).split(/[\\/]/).filter(Boolean).pop()}</h1>
      <div class="sm mono">{p.folder || "Chats that work outside any project folder"}</div>
      {#if p.branch}<div class="sm">branch: {p.branch}</div>{/if}
    {/each}
    <div class="cols2">
      <div>
        <div class="ghead">Memory</div>
        <select bind:value={memTierFilter} aria-label="which notes to show">
          <option value="">All notes</option>
          {#each Object.entries(NOTE_WORDS) as [tier, word]}<option value={tier}>{word}</option>{/each}
        </select>
        {#each memory.filter((m) => !memTierFilter || m.tier === memTierFilter) as m}
          <div class="row">
            <span>{m.text}</span>
            {#if m.tier}<span class="badge">{NOTE_WORDS[m.tier] ?? m.tier}</span>{/if}
            {#if m.section}<span class="sm">{m.section}</span>{/if}
            {#if m.said}<span class="sm">{m.said === "user" ? "you said it" : m.said}</span>{/if}
            {#if m.stale}<span class="sm warn">may be out of date</span>{/if}
            {#if m.source}
              <button class="mx" aria-label={`open source chat ${m.source}`} onclick={() => openChat(m.source)}>Source chat</button>
            {/if}
            <button class="mx" aria-label={`forget memory ${m.text.slice(0, 30)}`} onclick={() => forgetMemory = m}>Forget</button>
          </div>
        {:else}
          {#if confirmed.memory}<div class="sm">{memTierFilter ? "Nothing here yet" : "Nothing yet. Aura writes down what it should remember about this project"}</div>{/if}
        {/each}
      </div>
      <div>
        <div class="ghead">Rules</div>
        {#each notebook.rules ?? [] as r}
          <div class="row mono">
            <span>- {r}</span>
            <button class="mx" aria-label={`remove rule ${r}`} onclick={() => editRule("remove", r)}>Remove</button>
          </div>
        {:else}
          {#if confirmed.notebook}<div class="sm">No rules yet. Aura follows what you add here</div>{/if}
        {/each}
        <form class="findrow" onsubmit={(e) => { e.preventDefault(); void editRule("add", ruleText); }}>
          <input class="find" bind:value={ruleText} aria-label="new notebook rule" placeholder="Add a project rule" />
          <button class="accb" aria-label="add notebook rule" disabled={!ruleText.trim()}>Add</button>
        </form>
      </div>
    </div>
    <div class="ghead">To-do</div>
    {#each notebook.todo ?? [] as t}
      <div class="row"><span>{t.text}</span><span class="badge">{String(t.status).replaceAll("_", " ")}</span></div>
    {:else}{#if confirmed.notebook}<div class="sm">Nothing to do yet</div>{/if}{/each}
    <details class="morenotes">
      <summary>More: results, work log and instructions</summary>
    <div class="ghead">Results</div>
    {#each notebook.results ?? [] as line}<div class="row mono pre">{line}</div>{:else}{#if confirmed.notebook}<div class="sm">Nothing yet</div>{/if}{/each}
    <div class="ghead">Work log</div>
    {#each notebook.journal ?? [] as line}<div class="row mono pre">{line}</div>{:else}{#if confirmed.notebook}<div class="sm">Nothing yet</div>{/if}{/each}
    <div class="ghead">Proof of finished tasks</div>
    {#each notebook.receipts ?? [] as receipt}<div class="row mono">{receipt}</div>{:else}{#if confirmed.notebook}<div class="sm">Nothing yet</div>{/if}{/each}
    <div class="ghead">Instructions file (AGENTS.md) <button class="mx" aria-label="Open file — open standing instructions" onclick={reviewStandingOpen}>Open file</button></div>
    {#each notebook.standing ?? [] as line}<div class="row sm mono pre">{line}</div>{:else}{#if confirmed.notebook}<div class="sm">This project has no AGENTS.md</div>{/if}{/each}
    </details>
    <div class="foot mono">{notebook.footer}</div>
    {#if forgetMemory}
      <div class="card" role="alertdialog" aria-label="confirm memory forget">
        <div>Permanently forget this remembered fact?</div>
        <div class="sm pre">{forgetMemory.text}</div>
        <div class="row">
          <button class="accb" onclick={confirmMemoryForget}>Yes — forget</button>
          <button class="mx" onclick={() => forgetMemory = null}>Cancel</button>
        </div>
      </div>
    {/if}
  </div>

{:else if view === "team"}
  <div class="views">
    <h1>Team</h1>
    <div class="card">
      {#if teamStatus === "loading"}
        <div class="ct" role="status">loading Team status…</div>
      {:else if teamStatus === "unavailable"}
        <div class="ct">Team status unavailable</div>
        {#if team.note}<p class="sm warn">{team.note}</p>{/if}
      {:else if teamNow === "none"}
        <div class="ct">No team yet</div>
        <p class="sm">Work with other people on one project, each with their own Aura. Set up a team on this computer, or join one with the address and password you were given.</p>
        <p><button class="accb" onclick={setUpTeam}>Set up or join a team</button></p>
        <p class="sm">Aura asks you the rest in a chat.</p>
      {:else}
        <div class="ct" role="status"><span class="dot" class:on={teamNow === "online"} class:off={teamNow === "offline"}></span>{team.name || team.hub ? `${team.name || team.hub} — ` : ""}{stateWords[teamNow]}</div>
        {#if teamNow === "offline"}<p class="sm">The computer that runs the team's server may be off or on another network. Aura keeps trying, and sends your updates when it's back.</p>{/if}
      {/if}
      {#if team.user}<div class="sm">signed in as {team.user}</div>{/if}
      {#if team.error}<div class="sm warn">{team.error}</div>{/if}
      {#if team.queued}<div class="sm">{team.queued} update{team.queued === 1 ? "" : "s"} waiting to be sent</div>{/if}
      {#if team.broken?.length}<div class="sm warn">Some parts of the connection stopped working: {team.broken.join(", ")}. Ask Aura in a chat to fix it.</div>{/if}
      {#if team.mine?.length}
        <div class="ghead">Your open tasks</div>
        {#each team.mine as task}
          <div class="row">{#if team.task_url}<a class="ct tlink" href={`${team.task_url}${task.id}`} target="_blank" rel="noopener noreferrer" title="open this task in Teams">{task.title}</a>{:else}<span class="ct">{task.title}</span>{/if}{#if task.due}<span class="sm">due {task.due}</span>{/if}{#if task.blocked}<span class="badge warnb">blocked</span>{/if}</div>
        {/each}
      {/if}
      {#if team.working?.length}
        <div class="ghead">Working now</div>
        {#each team.working as task}
          <div class="row">{#if team.task_url}<a class="ct tlink" href={`${team.task_url}${task.id}`} target="_blank" rel="noopener noreferrer" title="open this task in Teams">{task.title}</a>{:else}<span class="ct">{task.title}</span>{/if}<span class="sm">{(task.who ?? []).join(", ")}</span>{#if task.files?.length}<span class="sm mono">{task.files.join(", ")}</span>{/if}</div>
        {/each}
      {/if}
      {#if team.app_url}
        <p><a class="accb" href={team.app_url} target="_blank" rel="noopener noreferrer">Open Teams</a></p>
        <p class="sm">Opens the Teams app in a new window. Sign in there with your team name and password.</p>
        {#if team.app_note}<p class="sm">{team.app_note}</p>{/if}
      {/if}
    </div>
  </div>

{:else if view === "library"}
  <div class="views">
    <div class="lbar">
    <div class="ltabs" role="tablist" aria-label="Library sections">
      {#each libTabsShown as t}
        <button class="lt" id={libraryTabDomId(t)} role="tab" aria-selected={libTab === t}
                tabindex={libTab === t ? 0 : -1} aria-controls={libraryPanelId}
                onclick={() => selectLibraryTab(t)} onkeydown={(e) => libraryCompositeKey(e, t)}>{LIB_TAB_WORDS[t]}</button>
      {/each}
    </div>
    {#if !LIB_DEV_TABS.includes(libTab)}
      <button class="ldev" aria-expanded={libDevShown} onclick={() => libDevOpen = !libDevOpen}>For developers</button>
    {/if}
    </div>
    <div class="library-panel" id={libraryPanelId} role="tabpanel" aria-labelledby={libraryTabDomId(libTab)}>
    {#if libTab === "skills"}
      <LibrarySkills {skills} aside={asideSkills} note={curatorNote} ready={confirmed.skills === true}
                     get={jget} post={jpost} reload={() => load()} review={reviewLibraryAction} />
    {:else if libTab === "mcp"}
      <LibraryApps added={mcpAdded} popular={mcpPopular} ready={confirmed.mcp === true}
                   post={jpost} reload={() => load()} review={reviewLibraryAction} />
    {:else if libTab === "tools"}
      <div class="card">
        <div class="row"><span class="ct">Put unused tools away in long chats</span><span class="badge mono">{toolsAutoPark ? "on" : "off"}</span></div>
        <div class="sm">When a long chat is summarised, tools it hasn't used are put away until they're needed. The tools of this chat don't change now.</div>
        <button class="mx" aria-label={`${toolsAutoPark ? "Turn off" : "Turn on"} — change automatic tool parking`} onclick={reviewAutomaticParking}>{toolsAutoPark ? "Turn off" : "Turn on"}</button>
      </div>
      {#if toolsNote}<div class="empty">{toolsNote}</div>{/if}
      {#each toolGroups as g}
        <div class="row">
          <span class="ct">{g.group}</span><span class="sm">({g.count})</span>
          <span class="badge mono">{g.sent ? "in use" : (g.parked ? "put away" : "ready when needed")}</span>
          <span class="grow"></span>
          <!-- the per-tool depth: about, cost, park -->
          <button class="mx" aria-label="{openTools === g.group ? 'Hide' : 'Show'} tools of {g.group}"
                  onclick={() => openTools = openTools === g.group ? "" : g.group}>
            {openTools === g.group ? "Hide tools" : "Show tools"}
          </button>
          {#if g.always || g.group === "core"}<span class="sm">always on</span>
          {:else}<Switch on={g.sent} label={`use ${g.group} tools`} disabled={!toolsEditable} change={(on) => toolGroup(g.group, on)} />{/if}
        </div>
        {#if openTools === g.group}
          {#each g.tools ?? [] as t (t.name)}
            <div class="row trow">
              <span class="ct mono">{t.name}</span>
              <span class="sm" title={t.about}>{t.about}</span>
              <span class="badge mono cost">{t.cost}</span>
              {#if g.group !== "core"}
                <button class="mx" aria-label="{t.sent ? 'Put away' : 'Bring back'} {t.name}"
                        disabled={!toolsEditable}
                        onclick={() => parkTool(t.name, t.sent)}>
                  {t.sent ? "Put away" : "Bring back"}
                </button>
              {/if}
            </div>
          {/each}
        {/if}
      {/each}
    {:else if libTab === "commands"}
      {#each commands as c}
        <div class="row"><span class="ct mono">/{c.name}</span><span class="sm">{c.what}</span>
          <button class="mx" aria-label={`open command ${c.name}`} onclick={() => reviewCommandOpen(c)}>Open</button>
        </div>
      {:else}
        {#if confirmed.commands}<div class="empty">No commands of your own yet. Ask Aura to make one, for example “make a /standup command”.</div>{/if}
      {/each}
    {:else if libTab === "hooks"}
      {#each hooks as h}
        <div class="row">
          <span class="ct">{HOOK_WORDS[h.event] ?? h.event}</span><span class="sm mono">{h.scripts.join(", ") || "no scripts"}</span>
          <span class="grow"></span>
          <Switch on={h.on} label={`run scripts for ${h.event}`} change={(on) => hookToggle(h.event, on)} />
        </div>
      {/each}
    {:else if libTab === "keys"}
      <!-- sign with your key: names only; values stay in the keychain -->
      <div class="ghead">Your signing keys</div>
      {#each keyList as k (k.name)}
        <div class="row">
          <span class="ct mono">{k.name}</span>
          {#if k.pub}<span class="sm mono">public {k.pub}…</span>{/if}
          <span class="badge okb mono">trusted publisher</span>
        </div>
      {:else}
        {#if confirmed.keys}<div class="sm">No signing keys yet. You only need one to share skills with other people.</div>{/if}
      {/each}
      <div class="row">
        <input class="find mono" bind:value={makeName} placeholder="new key name"
               aria-label="new key name" />
        <button class="accb" disabled={!makeName.trim()}
                onclick={() => keyCard = { kind: "make", name: makeName.trim() }}>Make key</button>
      </div>
      <div class="row">
        <input class="find mono" bind:value={signPack} placeholder="name of the skill to sign"
               aria-label="pack to sign" />
        <select bind:value={signKey} aria-label="key to sign with">
          <option value="">pick a key…</option>
          {#each keyList as k (k.name)}<option value={k.name}>{k.name}</option>{/each}
        </select>
        <button class="accb" disabled={!signKey || !signPack.trim()}
                onclick={() => keyCard = { kind: "sign", name: signKey, pack: signPack.trim() }}>
          Sign this skill
        </button>
      </div>
      {#if keyCard}
        <div class="card" role="alertdialog" aria-label="confirm key action">
          {#if keyCard.kind === "make"}
            <div>Make a signing key called “{keyCard.name}”? The secret half stays in {keyStoredIn}.
              Skills signed with it count as yours.</div>
            <button class="accb" onclick={makeKey} disabled={keyPending}>Make it</button>
          {:else}
            <div>Sign “{keyCard.pack}” with “{keyCard.name}”? Others can then check that it
              came from you and wasn't changed. If you use this skill now, you keep using it.</div>
            <button class="accb" onclick={signWithKey} disabled={keyPending}>Sign it</button>
          {/if}
          <button class="mx" onclick={() => keyCard = null} disabled={keyPending}>Not now</button>
        </div>
      {/if}
      {#if keyResult}
        <div class="card" role="status" aria-label="key result">
          {#if keyResult.ok}
            {#if keyResult.public_key}
              <div class="sm mono">made {keyResult.name} — public key
                {keyResult.public_key.slice(0, 16)}… (the private half never leaves
                {keyResult.stored_in})</div>
            {:else}
              <div class="sm mono">signed {keyResult.pack} with {keyResult.signed_with}</div>
            {/if}
          {:else}
            <div class="sm warn">{keyResult.error}</div>
          {/if}
        </div>
      {/if}
    {/if}
    </div>
  </div>

{:else if view === "jobs"}
  <div class="views">
    <h1>Scheduled</h1>
    <div class="lead">Jobs Aura does by itself, at the times you choose, in this project.{jobsElsewhere ? ` You have ${jobsElsewhere} more in other projects.` : ""}</div>
    {#if runner}
      <div class="row onoff" class:isoff={!runner.running}>
        <span>{runner.running ? "● Scheduled jobs are on." : "○ Scheduled jobs are off, so none of them runs on time."}</span>
        {#if runner.running}<button class="mx" onclick={() => runnerOff = true}>Turn off</button>
        {:else if runner.can_start}<button class="accb" aria-label="Turn on scheduled jobs" onclick={() => runnerConfirm = true}>Turn on scheduled jobs</button>{/if}
      </div>
      {#if !runner.running && !runner.can_start}
        <div class="sm">Aura can't turn them on by itself on this computer. Run <code>aura cron watch</code> in a terminal and leave it open.</div>
      {/if}
    {:else}
      <div class="sm warn" role="status">Aura can't tell if scheduled jobs are on right now.</div>
    {/if}
    {#if runnerOff && runner}
      <div class="ecard card" role="alertdialog" aria-label="confirm turning off scheduled jobs" tabindex="-1" use:ask>
        <div class="ct">Turn off scheduled jobs?</div>
        <div class="sm">No job in any project of this profile runs on time until you turn them on again. The jobs stay.</div>
        <div class="row"><button class="accb" onclick={stopRunner} disabled={runnerPending}>Turn off</button><button class="dis" onclick={() => runnerOff = false} disabled={runnerPending}>Keep them on</button></div>
      </div>
    {/if}
    {#if runnerConfirm && runner}
      <div class="ecard card" role="alertdialog" aria-label="confirm turning on scheduled jobs" tabindex="-1" use:ask>
        <div>Start running your scheduled jobs?</div>
        <div class="row"><button class="accb" onclick={startRunner} disabled={runnerPending}>Yes — turn on</button><button class="dis" onclick={() => runnerConfirm = false} disabled={runnerPending}>Cancel</button></div>
      </div>
    {/if}
    {#if runnerResult}
      <div class="sm {runnerResult.ok ? "" : "warn"}" role="status">{runnerResult.ok ? (runnerResult.notes ?? []).join(" · ") : (runnerResult.error || "scheduled jobs were not turned on")}</div>
    {/if}
    <form class="jnew" onsubmit={(e) => { e.preventDefault(); void previewJob(); }}>
      <input maxlength={4000} bind:value={jobText} placeholder="every morning at 9: summarise new issues" aria-label="new job in words" />
      <button class="accb" aria-label="Preview — preview schedule" disabled={!jobText.trim() || jobPreviewPending}>Preview</button>
    </form>
    <WhenPicker bind:when={jobWhen} words="As I wrote it" />
    {#if scheduleError}<div class="sm warn" role="alert">{scheduleError}</div>{/if}
    {#if jobPreview}
      <div class="ecard card" role="alertdialog" aria-label="confirm new schedule" tabindex="-1" use:ask>
        <div class="ct">{jobPreview.task}</div>
        <div class="sm">{jobPreview.when} · first run {jobPreview.first}</div>
        <div class="sm">Nothing has been scheduled yet.</div>
        <div class="row">
          <button class="accb" onclick={confirmJob} disabled={jobPending}>Create job</button>
          <button class="dis" onclick={() => jobPreview = null} disabled={jobPending}>Not now</button>
        </div>
      </div>
    {/if}
    {#if confirmed.jobs && !jobs.length}
      <div class="empty">No jobs yet. Write one above, or use a ready-made one below.</div>
    {/if}
    {#each jobs as j (j.id)}
      <JobRow job={j} post={jpost} reload={() => load()} openChat={openChildChat} />
    {/each}
    <div class="ghead">Ready-made jobs</div>
    {#each blueprints as b}
      <div class="row">
        <span class="ct">{jobWords(b.name ?? b)}</span><span class="sm">{b.about ?? ""}</span>
        <button class="mx" aria-label={`Use — ${jobWords(b.name)}`} onclick={() => chooseBlueprint(b)}>Use</button>
      </div>
    {#if bpSelected && bpSelected.name === b.name}
      <div class="card">
        {#each Object.keys(bpSelected.fields ?? {}) as field}
          <label class="row"><span class="sm fieldname">{fieldWords(field)}</span>
            <input class="find mono" bind:value={bpForm[field]} aria-label={`job ${field}`} />
          </label>
        {/each}
        <div class="row"><button class="accb" aria-label={`Preview — ${jobWords(bpSelected.name)}`} onclick={previewBlueprint} disabled={jobPreviewPending}>Preview</button>
          <button class="dis" onclick={() => bpSelected = null}>Cancel</button></div>
      </div>
    {/if}
    {/each}
  </div>

{:else if view === "agents"}
  <div class="views">
    <h1>Agents</h1>
    <div class="lead">Helpers are copies of Aura that work on a job of their own while you carry on.</div>
    <form class="jnew" onsubmit={(e) => { e.preventDefault(); dispatch(); }}>
      <textarea rows={3} bind:value={dispatchText}
                placeholder="Give a helper a job. One job per line."
                aria-label="jobs for helpers"></textarea>
      <button class="accb" disabled={!dispatchText.trim() || dispatchPending}>Start</button>
    </form>
    {#if dispatchPreview}
      <div class="card" role="alertdialog" aria-label="confirm helper start">
        <div class="ct">Start {dispatchPreview.tasks.length} helper{dispatchPreview.tasks.length === 1 ? "" : "s"}?</div>
        {#each dispatchPreview.tasks as item}<div class="sm pre">{item.task}</div>{/each}
        <div class="sm">Nothing has been started yet.</div>
        <div class="row">
          <button class="accb" onclick={confirmDispatch} disabled={dispatchPending}>Yes — start</button>
          <button class="dis" onclick={() => dispatchPreview = null} disabled={dispatchPending}>Not now</button>
        </div>
      </div>
    {/if}
    {#if agents.some((a) => a.status !== "running")}
      <button class="mx" onclick={clearAgents}>Clear finished</button>
    {/if}
    {#each agents as a}
      <div class="row helper">
        <span class="ct what">{a.task || a.name}</span>
        <span class="badge" class:okb={a.status === "done"} class:warnb={a.status === "failed"}>{agentWords[a.status] ?? a.status}</span>
        <span class="sm" aria-label={`elapsed for ${a.name || a.id}`}>{elapsedLabel(a.started, a.finished)}</span>
        {#if a.status === "running"}
          <button class="mx" onclick={() => { steerOpen = steerOpen === a.id ? null : a.id; }}>Tell it something</button>
          <button class="mx stop" onclick={() => agentStop(a)}>Stop</button>
        {:else}
          <button class="mx" onclick={() => agentCollect(a)}>See result</button>
        {/if}
      </div>
      {#if a.status === "failed" && a.error}<div class="sm warn">{a.error}</div>{/if}
      {#if steerOpen === a.id && a.status === "running"}
        <form class="jnew steer" onsubmit={(e) => { e.preventDefault(); void agentSteer(a); }}>
          <textarea class="mono" rows={2} bind:value={steerDrafts[a.id]}
                    aria-label={`guidance for ${a.name || a.id}`}
                    placeholder="tell this helper something"></textarea>
          <button class="accb" disabled={steerPending[a.id]}>Send</button>
        </form>
        {#if steerResults[a.id]}
          <div class="sm" role="status" aria-label={`steer result for ${a.name || a.id}`}>
            {steerResults[a.id]}
          </div>
        {/if}
      {/if}
    {:else}
      {#if confirmed.agents}<div class="empty">No helpers working right now.</div>{/if}
    {/each}
    {#if collected?.ok}
      <div class="card" role="status" aria-label="collected result">
        <div><span class="ct">{collected.task || collected.name}</span>
          <span class="badge">{agentWords[collected.status] ?? collected.status}</span></div>
        <div class="result pre">{collected.summary || collected.error || "It ended without writing an answer."}</div>
        {#if collected.chat_id}
          <button class="accb start" onclick={() => openChildChat(collected.chat_id)}>Open its chat</button>
        {/if}
      </div>
    {/if}
  </div>
{/if}

<style>
.morenotes > summary { cursor: pointer; padding: 12px 0; color: var(--text-2); font: 600 13.5px/1.3 var(--display); }
.morenotes > summary:hover { color: var(--text); }
.views { padding: 20px 24px; display: grid; gap: 10px; align-content: start; overflow: auto; }
.views > h1 { font: 600 20px/1.25 var(--display); letter-spacing: -.015em; margin: 0 0 4px; }
.lead { color: var(--muted); font-size: 13px; margin: -4px 0 4px; }
.onoff { justify-content: space-between; }
.onoff.isoff { border: 1px solid var(--line-strong); border-radius: var(--r-big); padding: 10px 14px; background: var(--raised); color: var(--text); }
.start { justify-self: start; }
.fieldname { min-width: 130px; }
.helper .what { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.helper .mx { margin-left: 0; }
.result { color: var(--text-2); font-size: 13px; overflow-wrap: anywhere; }
.viewtools { display: flex; justify-content: flex-end; padding: 4px 16px 0; }
.readfault { padding: 6px 16px; }
.search { background: var(--raised-2); border: 1px solid var(--line-2); color: var(--text);
  border-radius: var(--r-ctl); padding: 8px 12px; font: inherit; }
.ghead { color: var(--text); font: 600 14px/1.3 var(--display); margin: 14px 0 6px; }
.crow { display: flex; gap: 8px; align-items: center; background: none; border: none;
  border-bottom: 1px solid var(--line); padding: 6px 4px; cursor: pointer; color: var(--text-2);
  font: inherit; text-align: left; width: 100%; }
.crow:hover { background: var(--hover); }
.copen { display: flex; flex: 1; min-width: 0; gap: 8px; align-items: center;
  background: none; border: none; padding: 0; color: var(--text-2); font: inherit;
  text-align: left; cursor: pointer; }
.ct { color: var(--text); }
.obadge { color: var(--muted); font-size: 11px; }
.mx { background: none; border: none; color: var(--muted); cursor: pointer; font-size: 11.5px;
  margin-left: auto; padding: 0 4px; }
.mx:disabled { opacity: 0.45; cursor: default; }
.row { display: flex; gap: 8px; align-items: center; padding: 3px 0; font-size: 13px;
  color: var(--text-2); }
.sm { color: var(--muted); font-size: 12px; }
.grow { flex: 1; }
.badge { font-size: 10.5px; border: 1px solid var(--line); border-radius: 999px; padding: 0 6px; }
.okb { color: var(--ok); border-color: var(--ok); }
.warnb { color: var(--warn); border-color: var(--warn); }
.warn { color: var(--warn); }
.card { border: 1px solid var(--line); border-radius: var(--r-big); padding: 14px 16px;
  background: var(--raised); display: grid; gap: 6px; box-shadow: var(--shadow); }
.accb { background: var(--acc); color: var(--on-acc); border: none; border-radius: var(--r-ctl);
  padding: 6px 14px; cursor: pointer; font: inherit; font-size: 13px; font-weight: 600; }
.accb:hover:not(:disabled) { filter: brightness(1.08); }
.tlink { color: var(--text); text-decoration: none; }
.tlink:hover, .tlink:focus-visible { color: var(--acc); text-decoration: underline; }
.dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 8px; background: var(--muted); }
.dot.on { background: var(--ok, var(--acc)); }
.dot.off { background: var(--warn); }
a.accb { display: inline-block; text-decoration: none; }
.dis { background: none; border: 1px solid var(--line-strong); border-radius: 4px;
  color: var(--text-2); cursor: pointer; font: inherit; font-size: 12px; padding: 4px 12px; }
.jnew { display: flex; gap: 8px; }
.findrow { display: flex; gap: 8px; }
.find { flex: 1; background: var(--bg); border: 1px solid var(--line-strong);
  color: var(--text); border-radius: 4px; padding: 6px 10px; font: inherit; }
.pre { white-space: pre-wrap; }
.jnew input, .jnew textarea { flex: 1; background: var(--bg); border: 1px solid var(--line-strong);
  color: var(--text); border-radius: 4px; padding: 6px 10px; font: inherit; }
.steer textarea { resize: vertical; min-height: 38px; }
.cols2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.lbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.ltabs { display: flex; gap: 4px; }
.ldev { background: none; border: 0; color: var(--text-2); cursor: pointer; font-size: 12.5px; padding: 4px 2px; }
.ldev::before { content: "›"; display: inline-block; margin-right: 5px; transition: transform var(--t-fast) var(--ease); }
.ldev[aria-expanded="true"]::before { transform: rotate(90deg); }
.ldev:hover, .ldev:focus-visible { color: var(--text); }
.library-panel { display: grid; gap: 6px; }
.lt { background: none; border: 1px solid var(--line); border-radius: 4px; color: var(--text-2);
  cursor: pointer; padding: 3px 10px; font: inherit; font-size: 12px; }
.lt[aria-selected="true"] { background: var(--accent); color: var(--on-accent); border-color: var(--accent); }
.empty { color: var(--muted); padding: 24px 0; text-align: center; }
.trow { padding-left: 18px; }
.cost { flex-shrink: 0; }
.foot { color: var(--muted); font-size: 11.5px; margin-top: 8px; }
.mono { font-family: var(--mono, monospace); }
select { background: var(--raised); color: var(--text-2); border: 1px solid var(--line);
  border-radius: 4px; font: inherit; font-size: 12px; }
</style>
