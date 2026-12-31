<!-- Pages.svelte — Safety (keys/grades/doctor), Insights,
Settings›Options (generated from the registry), and Models. -->

<script lang="ts">
import { ask } from "../lib/ask";
import { featureWords, guardWords, presetWords } from "../lib/words";
import { fetchApi, hello } from "../lib/api";
import { ui, persist } from "../lib/state.svelte";
import { FEATURE_SWITCHES } from "../panel/switchData";
import { GROUPS, OPTION_WORDS, TERMINAL_KEYS, UPDATE_KEYS, optionAbout, optionName, says, undoneWords } from "../lib/option-words";
import OptionRow from "./OptionRow.svelte";
import ImportAgents from "./ImportAgents.svelte";

let { view = "safety", part = "", area = "all", pane = "a", reloadPage = () => window.location.reload() }: {
  view?: string; part?: string; area?: string; pane?: "a" | "b"; reloadPage?: () => void;
} = $props();
// Settings shows one part at a time; "all" is the whole page.
const TIERS: Record<string, [string, string]> = {
  read: ["Look", "Read files and lists. Nothing changes."],
  write: ["Change files", "Only inside the project, or a folder you allowed."],
  execute: ["Run commands and use the internet", "Asks you first, unless you allowed it."],
};
const TOOLS: Record<string, string> = {
  read_file: "Read a file", write_file: "Wrote a file", edit_file: "Changed a file", list_files: "Listed files",
  search_files: "Searched files", locate: "Looked for a file", run_command: "Ran a command", run_checks: "Ran the project's checks",
  web_search: "Searched the web", web_crawl: "Read a web page", browser_run: "Used the browser", finding_add: "Noted a result",
  todo_write: "Updated the plan", notes_write: "Wrote a note", memory_write: "Remembered something", memory_forget: "Forgot something",
  clarify: "Asked you", delegate: "Started a helper", skill_load: "Loaded a skill", team_status: "Looked at the team",
};
/** A tool in plain words; a connected app's tool by its own name. */
function toolName(call: string): string {
  if (TOOLS[call]) return TOOLS[call]!;
  const words = call.replace(/^mcp__/, "").split("__").map((w) => w.replaceAll("_", " "));
  return call.startsWith("mcp__") ? `${words[0]}: ${words.slice(1).join(" ")}` : words.join(" ").replace(/^./, (c) => c.toUpperCase());
}
const shows = (name: string) => area === "all" || area === name;
const modelListId = pane === "b" ? "b-model-list" : "model-list";

type Opt = { key: string; section: string; label: string; about: string;
             kind: string; choices: string[]; value: string; changed: boolean; user_only: boolean;
             lo?: number | null; hi?: number | null; cost?: string; needs?: string };
type Feature = { name: string; meaning: string; on: boolean; user_only: boolean };
type FeaturePreset = { name: string; features: string[]; active: boolean };
type StatusLine = { available: string[]; active: string[] };

let options = $state<Opt[]>([]);
let features = $state<Feature[]>([]);
let featurePresets = $state<FeaturePreset[]>([]);
let statusLine = $state<StatusLine>({ available: [], active: [] });
const featureRows = $derived(features.filter((feature) => FEATURE_SWITCHES.includes(feature.name)));
let keys = $state<any[]>([]);
let personaFolder = $state("");
let doctor = $state<any[]>([]);
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
type UsageRow = {
  day?: string; model?: string; task?: string; runs: number;
  in: number; out: number; cached: number; cost: number | null; unknown: number;
};
let usageByDay = $state<UsageRow[]>([]);
let usageByModel = $state<UsageRow[]>([]);
let usageByTask = $state<UsageRow[]>([]);
let usageLoaded = $state(false);
let usageError = $state("");
let usageSince = $state("");             // "" = all time
let usageScope = $state("project");
let usageTurn = 0;
let models = $state<any[]>([]);
let currentModel = $state("");
let chatModel = $state<{ setup: string; model: string } | null>(null);   // what the open chat uses
const defaultModel = $derived(models.find((m) => (m.id || m.name) === currentModel)?.model || "");
const inThisChat = (m: any) => !!chatModel && chatModel.setup === (m.id || m.name) && chatModel.model === m.model;
const runsWhere = (m: any) => m.kind === "cloud" ? "in the cloud" : m.kind === "local" ? "on this computer"
  : m.provider && m.provider !== "openai-compatible" ? "with an API key" : "another address";
// A local app Aura knows about but no model was picked for: folded away.
const unusedModel = (m: any) => m.kind === "local" && m.model === "" && (m.id || m.name) !== currentModel && !inThisChat(m);
const modelsUsed = $derived(models.filter((m) => !unusedModel(m)));
const modelsUnused = $derived(models.filter(unusedModel));
let newValue = $state<Record<string, string>>({});
let keyFault = $state("");
let keyBusy = $state(false);
let safety = $state<any>(null);
let auditCheck = $state<any>(null);
const history = $derived<any[]>(auditCheck?.history ?? safety?.history ?? []);
let auditBusy = $state(false);
let auditState = $derived<any>(auditCheck?.audit ?? safety?.audit_verification);
let receiptState = $derived<any>(auditCheck?.receipts ?? safety?.receipt_verification);
let grants = $state<any[]>([]);
let suggestions = $state<any[]>([]);
let protFiles = $state<any[]>([]);
let secrets = $state<any>(null);
let ctxCard = $state<any>(null);
let updates = $state<any>(null);
let pendingUpdate = $state<{ operation: "update" | "rollback"; latest: string; sum?: string } | null>(null);
let updateBusy = $state(false);
let updateResult = $state<{ text: string; restart: boolean } | null>(null);
let licences = $state<any[]>([]);
let priceForm = $state<Record<string, string>>({});

async function jget(u: string): Promise<any> {
  try {
    const r = await fetchApi(u, { headers: { "X-Aura-App": "1" } });
    return r.ok ? r.json() : null;
  } catch { return null; }
}
async function jpost(u: string, b: any, preview = false): Promise<any> {
  const r = await fetchApi(u, { method: "POST",
    headers: { "X-Aura-App": "1", "Content-Type": "application/json",
      ...(preview ? { "X-Aura-Preview": "1" } : {}) },
    body: JSON.stringify(b) });
  if (r.ok) return r.json();
  let error = null;
  try {
    const data = await r.json();
    error = typeof data?.error === "string" ? data.error : null;
  } catch { /* a non-JSON error keeps the caller's generic fallback */ }
  return { ok: false, error };
}

async function verifySafetyAudit() {
  if (auditBusy) return;
  auditBusy = true;
  try {
    auditCheck = await jpost("/api/v1/safety/audit/verify", {});
  } catch (error) {
    auditCheck = { ok: false, error: error instanceof Error
      ? error.message : "The history could not be checked." };
  } finally {
    auditBusy = false;
  }
}

async function loadUsage() {
  const turn = ++usageTurn;              // a slower, older answer never replaces a newer one
  usageLoaded = false;
  usageError = "";
  const rest = `${usageSince ? `&since=${usageSince}` : ""}${usageScope === "all" ? "&scope=all" : ""}`;
  const [days, byModel, tasks] = await Promise.all(["day", "model", "task"].map((by) =>
    jget(`/api/v1/insights/usage?by=${by}${rest}`)));
  if (turn !== usageTurn) return;
  const ok = !!(days && byModel && tasks);
  usageByDay = ok ? days.rows ?? [] : [];
  usageByModel = ok ? byModel.rows ?? [] : [];
  usageByTask = ok ? tasks.rows ?? [] : [];
  if (!ok) usageError = "Usage and cost could not be read.";
  usageLoaded = true;
}

async function load() {
  if (view === "settings") {
    const d = await jget("/api/v1/options");
    options = d?.options ?? [];
    features = d?.features ?? [];
    featurePresets = d?.feature_presets ?? [];
    statusLine = d?.status_line ?? { available: [], active: [] };
  }
  if (view === "safety" && area === "advanced") {
    const [d, persona] = await Promise.all([jget("/api/v1/options"), jget("/api/v1/persona")]);
    options = d?.options ?? [];
    personaFolder = persona?.folder ?? "";
  }
  if (view === "safety") {
    // 9.1.x — the page's depth reads arrive together; each defaults empty so
    // one lagging route can't blank the page
    const [d, gr, sg, pr, sec] = await Promise.all([
      jget("/api/v1/safety"), jget("/api/v1/safety/grants"),
      jget("/api/v1/safety/suggestions"), jget("/api/v1/safety/protected"),
      jget("/api/v1/safety/secrets")]);
    if (d?.keys_locked !== undefined) ui.keysLocked = d.keys_locked;
    keys = d?.keys ?? []; doctor = d?.doctor ?? []; safety = d;
    if (area === "advanced") void checkHealth();
    grants = gr?.grants ?? []; suggestions = sg?.suggestions ?? [];
    protFiles = pr?.protected ?? []; secrets = sec?.secrets ?? null;
  }
  if (view === "insights") {
    const [ctx] = await Promise.all([jget("/api/v1/insights/context"), loadUsage()]);
    ctxCard = ctx;
  }
  if (view === "help") {
    const chat = ui.currentChatId;
    const [d, mine] = await Promise.all([jget("/api/v1/models"),
      chat ? jget(`/api/v1/chats/${encodeURIComponent(chat)}/settings`) : null]);
    chatModel = mine?.provider ? { setup: mine.provider, model: mine.model ?? "" } : null;
    models = d?.models ?? [];
    currentModel = d?.current ?? "";
    warnings = d?.warnings ?? [];   // ask-once context warnings
    setupHelp = d?.setup_help ?? [];
  }
  if (view === "safety") {
    // the bring-over scan and the channels list load beside
    // the page's other depth reads (each defaults empty so one lag can't blank)
    const [cc, ch, phone] = await Promise.all([
      jget("/api/v1/safety/import-candidates"), jget("/api/v1/channels"),
      jget("/api/v1/channels/phone/approvals")]);
    importCands = cc?.candidates ?? [];
    channels = ch?.channels ?? []; chanMeta = ch;
    phoneApprovals = phone?.approvals ?? [];
  }
  if (view === "dev") {
    const [diagnostics, recordings, evals] = await Promise.all([
      jget("/api/v1/dev"), jget("/api/v1/dev/regress"), jget("/api/v1/dev/eval")]);
    dev = diagnostics;
    devRegress = recordings;
    devEval = evals;
  }
  if (view === "settings") {
    const [up, li] = await Promise.all([
      jget("/api/v1/updates"), jget("/api/v1/licenses")]);
    updates = up ?? null; licences = li?.licences ?? [];
  }
}

async function reviewUpdate() {
  if (updateBusy) return;
  updateBusy = true;
  updateResult = null;
  try {
    const info = await jget("/api/v1/updates/check");
    if (info?.ok !== true) {
      updateResult = { text: info?.error || "The release could not be checked.", restart: false };
      return;
    }
    updates = { ...updates, ...info };
    if (!info.newer) {
      updateResult = { text: info.said || "You have the newest version.", restart: false };
      return;
    }
    if (updates.can_update === false) return;
    pendingUpdate = { operation: "update", latest: String(info.latest), sum: String(info.sum) };
  } catch (error) {
    updateResult = { text: error instanceof Error ? error.message : "The release could not be checked.", restart: false };
  } finally {
    updateBusy = false;
  }
}

function reviewRollback() {
  if (!updateBusy && updates?.can_update && updates.rollback)
    pendingUpdate = { operation: "rollback", latest: String(updates.rollback) };
}

async function confirmUpdate() {
  if (updateBusy || !pendingUpdate) return;
  const pending = pendingUpdate;
  pendingUpdate = null;
  updateBusy = true;
  try {
    const body: any = { operation: pending.operation, confirm: true };
    if (pending.operation === "update") body.expected_sum = pending.sum;
    const reply = await jpost("/api/v1/updates/apply", body);
    const text = reply?.error || reply?.result?.message ||
      (reply?.ok ? "The change was accepted." : "The update did not finish.");
    if (reply?.ok === true && reply?.restart_required === true) {
      updateResult = { text, restart: true };
      const checked = await hello();
      if ("error" in checked) {
        updateResult = {
          text: `${text} The app was not reloaded because its API version could not be verified: ${checked.error}`,
          restart: true,
        };
        return;
      }
      reloadPage();
      return;
    }
    updateResult = { text, restart: false };
    await load();
  } catch (error) {
    updateResult = {
      text: error instanceof Error ? error.message :
        "The result could not be confirmed. Check the CLI install record before retrying.",
      restart: false,
    };
  } finally {
    updateBusy = false;
  }
}

type PendingPrice = { key: string; name: string; input: number; output: number };
let pendingPrice = $state<PendingPrice | null>(null);
let priceBusy = $state(false);
let priceFault = $state("");

function reviewPrice(model: any) {
  priceFault = "";
  const key = String(model.key || "");
  const i = priceForm[key + ":in"], o = priceForm[key + ":out"];
  if (!key || (!i && !o)) return;
  if ([i, o].some((v) => v && !(Number(v) >= 0))) {
    priceFault = "A price is a number, 0 or more, in dollars per million tokens.";
    return;
  }
  pendingPrice = {
    key,
    name: String(model.name || model.id || key),
    input: parseFloat(i ?? "0"),
    output: parseFloat(o ?? "0"),
  };
}

async function confirmPrice() {
  if (priceBusy || !pendingPrice) return;
  const pending = pendingPrice;
  pendingPrice = null;
  priceBusy = true;
  try {
    const result = await jpost("/api/v1/models/price", {
      key: pending.key, in: pending.input, out: pending.output,
    });
    if (!result?.ok) {
      priceFault = result?.error || "the model price could not be saved";
      return;
    }
    await load();
  } catch {
    priceFault = "couldn't reach Aura — the model price was not saved";
  } finally {
    priceBusy = false;
  }
}

// 9.4 — model depth: use/test/prompt/fallback/localfit/proxy + paste-an-endpoint.
// Every mutating action sits behind a confirm card; keys never come back out.
let warnings = $state<any[]>([]);
let useRow = $state<{ id: string; scope: string } | null>(null);
let useMsg = $state<any>(null);
let testOut = $state<any>(null);
let testPreview = $state<any>(null);
let promptState = $state<any>(null);
let fbState = $state<any>(null);
let fbPick = $state<string[]>([]);
let fbFault = $state("");
let fitState = $state<any>(null);
let proxyState = $state<any>(null);
let proxyConfirm = $state<boolean | null>(null);
let proxyBusy = $state(false);
let addForm = $state<Record<string, string>>({});
let addWhere = $state("");                      // a provider's name, "" = an address
let addFound = $state<string[] | null>(null);   // the models that address or key gives
let addBusy = $state(false);
let addMsg = $state<any>(null);
let setupHelp = $state<any[]>([]);
let warningReview = $state<any | null>(null);
let makerPreview = $state<any | null>(null);
let makerResult = $state<any | null>(null);
let helperConfirm = $state<any | null>(null);
let helperUseResult = $state<any | null>(null);
let helperTestPreview = $state<any | null>(null);
let helperTestResult = $state<any | null>(null);
let promptResetConfirm = $state(false);

async function doUse(r: { id: string; scope: string }) {
  const body = r.scope === "chat" ? { ...r, chat_id: ui.currentChatId } : r;
  useMsg = await jpost("/api/v1/models/use", body);
  if (useMsg?.ok) await load();
}
async function testModel(id: string) {
  const d = await jpost("/api/v1/models/test", { id }, true);
  if (d?.preview) testPreview = d;
  else testOut = d ?? { ok: false, error: "could not estimate the test cost" };
}
async function confirmModelTest() {
  const id = testPreview?.id;
  testPreview = null;
  if (!id) return;
  testOut = await jpost("/api/v1/models/test", { id });
}
function showPromptClick() {
  void jget("/api/v1/models/prompt").then((d) => { promptState = d; });
}
function showFallback() {
  void jget("/api/v1/models/fallback").then((d) => {
    fbState = d; fbFault = "";
    fbPick = (d?.chain ?? []).filter((x: any) => !x.primary && x.configured).map((x: any) => x.name);
  });
}
function showLocalFit() {
  void jget("/api/v1/models/localfit").then((d) => { fitState = d; });
}
function showProxy() {
  void jget("/api/v1/models/proxy").then((d) => { proxyState = d; });
}
async function confirmProxyChange(enabled: boolean) {
  if (proxyBusy) return;
  proxyConfirm = null;
  proxyBusy = true;
  try {
    proxyState = await jpost("/api/v1/models/proxy", { enabled, confirm: true });
  } catch {
    proxyState = { ok: false, running: proxyState?.running,
      error: "couldn't reach Aura — the scope proxy was not changed" };
  } finally {
    proxyBusy = false;
  }
}
async function resetPrompt() {
  const previous = promptState;
  promptResetConfirm = false;
  const result = await jpost("/api/v1/models/prompt", {});
  promptState = result?.ok ? { ...previous, ...result } : result;
}
async function reviewMaker(model: any) {
  const id = model.id || model.name;
  const result = await jpost("/api/v1/models/use", { id, scope: "sampling", choice: "maker" }, true);
  if (result?.preview) makerPreview = { id, ...result };
  else makerResult = result ?? { ok: false, error: "maker settings could not be read" };
}
async function confirmMaker(choice: "maker" | "aura" = "maker") {
  const pending = makerPreview;
  if (!pending) return;
  makerResult = await jpost("/api/v1/models/use", {
    id: pending.id, scope: "sampling", choice,
  });
  if (makerPreview === pending) makerPreview = null;
}
async function confirmHelper() {
  const pending = helperConfirm;
  if (!pending) return;
  helperUseResult = await jpost("/api/v1/models/use", { id: pending.id, scope: "helper" });
  if (helperConfirm === pending) helperConfirm = null;
}
async function reviewHelperTest(model: any) {
  const result = await jpost("/api/v1/models/test", { helper: true }, true);
  if (result?.preview) helperTestPreview = result;
  else helperTestResult = result ?? { ok: false, error: "helper test could not be estimated" };
}
async function confirmHelperTest() {
  const pending = helperTestPreview;
  helperTestPreview = null;
  if (!pending) return;
  helperTestResult = await jpost("/api/v1/models/test", { helper: true });
}
function modelTested(value: any): string {
  if (!value) return "not tested";
  if (typeof value === "object" && value.at)
    return `${value.ok === false ? "failed" : "tested"} ${new Date(value.at * 1000).toLocaleString()}`;
  if (typeof value === "number") return `tested ${new Date(value * 1000).toLocaleString()}`;
  return String(value);
}
function toggleBackup(id: string) {
  fbPick = fbPick.includes(id) ? fbPick.filter((n) => n !== id) : [...fbPick, id];
}
async function saveFallback() {
  const r = await jpost("/api/v1/models/fallback", fbPick.length ? { chain: fbPick } : { chain: [], clear: true });
  fbFault = r?.ok ? "" : r?.error || "the backup models were not saved";
  if (r?.ok) showFallback();
}
const addHelp = $derived(setupHelp.find((x) => x.name === addWhere) ?? null);
function addBody(): Record<string, string> {
  const base = addHelp ? addHelp.base_url ?? "" : (addForm.base_url ?? "").trim();
  return { ...(base ? { base_url: base } : {}), ...(addForm.key ? { key: addForm.key } : {}) };
}
async function findModels() {
  const body = addBody();
  if (addBusy || !Object.keys(body).length) return;
  addBusy = true; addMsg = null; addFound = null;
  try {
    const r = await jpost("/api/v1/models/add", body, true);
    if (r?.ok) { addFound = r.models ?? []; if (!addHelp) addForm.base_url = r.base_url ?? addForm.base_url; }
    else addMsg = r ?? { ok: false };
  } catch { addMsg = { ok: false, error: "couldn't reach Aura — nothing was added" }; }
  finally { addBusy = false; }
}
async function addModel() {
  const model = (addForm.model ?? "").trim();
  if (addBusy || !model) return;
  addBusy = true;
  try {
    addMsg = await jpost("/api/v1/models/add", { ...addBody(), model });
    if (addMsg?.ok) { addForm = {}; addFound = null; await load(); }
  } catch { addMsg = { ok: false, error: "couldn't reach Aura — nothing was added" }; }
  finally { addBusy = false; }
}
$effect(() => { void view; void ui.modelGen; void load(); });

let optionFault = $state("");
async function setOpt(key: string, value: string): Promise<boolean> {
  optionFault = "";
  const result = await jpost("/api/v1/options", { key, value });
  if (key.startsWith("features.")) featureResult = result;
  if (!result?.ok) {
    if (!key.startsWith("features.")) optionFault = result?.error || "The setting was not changed.";
    return false;
  }
  if (key === "look.theme" && ["auto", "light", "dark"].includes(value)) {
    ui.theme = value;
    persist();
  }
  const enabled = ["on", "true", "yes", "True"].includes(value);
  if (key === "look.reduce_motion")
    ui.motionReduced = enabled || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (key === "look.contrast")
    ui.contrast = enabled || window.matchMedia("(prefers-contrast: more)").matches;
  if (key === "look.colour_blind") ui.colourBlind = enabled;
  if (key === "look.screen_reader") ui.access = value;
  if (key === "desktop.send_key") ui.sendKey = value;
  if (key === "updates.path") { pendingUpdate = null; updateResult = null; }
  if (key === "desktop.notify") {
    ui.notify = value;
    if (value !== "off" && typeof Notification !== "undefined" && Notification.permission === "default")
      ui.notifyAskOpen = true;
  }
  await load();
  return true;
}

/** For one row: "" when it was saved, else why not. */
async function setRow(key: string, value: string): Promise<string> {
  const ok = await setOpt(key, value);
  const why = optionFault;
  optionFault = "";
  undoSaid = "";
  return ok ? "" : why.replace(/^rejected: /, "").replace(`${key}: `, "");
}

let statusBusy = $state(false);
async function setStatusLinePart(part: string, checked: boolean, input: HTMLInputElement) {
  if (statusBusy) return;
  optionFault = "";
  const active = statusLine.available.filter((item) =>
    item === part ? checked : statusLine.active.includes(item));
  if (!active.length) {
    input.checked = true;
    optionFault = "The terminal status line needs at least one item.";
    return;
  }
  statusBusy = true;
  try {
    const result = await jpost("/api/v1/options", { key: "look.statusline", value: active });
    if (!result?.ok) {
      optionFault = result?.error || "the status line was not changed";
      await load();
      return;
    }
    await load();
  } finally {
    statusBusy = false;
  }
}

let pendingPreset = $state<string | null>(null);
let featureBusy = $state(false);
let featureResult = $state<any>(null);
async function confirmPreset() {
  const preset = pendingPreset;
  pendingPreset = null;
  if (!preset || featureBusy) return;
  featureBusy = true;
  try {
    featureResult = await jpost("/api/v1/options", { key: "features.preset", value: preset });
    if (featureResult?.ok) await load();
  } finally {
    featureBusy = false;
  }
}

// the options finder: the typed words go to /options/find (bm25 over
// the registry); hits rank first, plain substring matches stay visible.
let optQ = $state("");
let findOrder = $state<string[]>([]);
async function onFind() {
  const q = optQ.trim();
  if (!q) { findOrder = []; return; }
  const d = await jget(`/api/v1/options/find?q=${encodeURIComponent(q)}`);
  findOrder = (d?.options ?? []).map((o: Opt) => o.key);
}
const shown = $derived.by(() => {
  const q = optQ.trim();
  if (!q) return options;
  const rank = (k: string) => { const i = findOrder.indexOf(k); return i < 0 ? 9999 : i; };
  return options
    .filter((o) => findOrder.includes(o.key) ||
      says(`${o.key} ${o.label} ${o.about} ${optionName(o)} ${optionAbout(o)}`, q))
    .sort((a, b) => rank(a.key) - rank(b.key));
});

// The tool groups are for people tuning Aura: they sit under Advanced, and the
// finder on the General part still finds them.
const toolOptions = $derived(options.filter((o) => o.section === "Tools"));
const searching = $derived(!!optQ.trim());
const featuresShown = $derived(searching
  ? featureRows.filter((f) => says(`${f.name} ${featureWords(f.name)} ${f.meaning}`, optQ)) : featureRows);
const byKey = $derived(new Map(options.map((o) => [o.key, o])));
const pickRows = (keys: string[]) => keys.map((k) => byKey.get(k)).filter((o): o is Opt => !!o);
const placed = new Set([...GROUPS.flatMap((g) => g.keys), ...TERMINAL_KEYS, ...UPDATE_KEYS, "assist.level"]);   // the last one is on Safety and keys
const fineRows = $derived(options.filter((o) => !placed.has(o.key) && o.section !== "Tools"));

// A deep-link from the discovery page lands in settings with the option's
// key already in the finder, ranked first through /options/find.
$effect(() => {
  if (view === "settings" && ui.settingsQuery) {
    optQ = ui.settingsQuery;
    ui.settingsQuery = "";
    void onFind();
  }
});

// undo last change: only through the confirm card, like everything
// else that rewrites settings.
let undoConfirm = $state(false);
let undoSaid = $state("");
const notifyBlocked = typeof Notification !== "undefined" && Notification.permission === "denied";
async function doUndo() {
  const back = await jpost("/api/v1/options/undo", {});
  undoSaid = back?.message ? undoneWords(back.message) : back?.error || "Nothing was undone.";
  await load();
  for (const [key, set] of [["desktop.send_key", (v: string) => ui.sendKey = v], ["desktop.notify", (v: string) => ui.notify = v],
    ["look.contrast", (v: string) => ui.contrast = v === "on"], ["look.colour_blind", (v: string) => ui.colourBlind = v === "on"],
    ["look.reduce_motion", (v: string) => ui.motionReduced = v === "on"], ["look.screen_reader", (v: string) => ui.access = v],
    ["look.theme", (v: string) => { if (["auto", "light", "dark"].includes(v)) { ui.theme = v; persist(); } }]] as const) {
    const now = byKey.get(key)?.value;
    if (back?.message?.includes(` ${key} `) && now) set(now);
  }
}

// doctor fix cards: the fix line becomes a card; its action runs only
// after the yes (the ChatView error-card routing, mirrored).
let fixRow = $state<any>(null);
let fixBusy = $state(false);
let fixResult = $state<any>(null);
const openCheck = (to: string) => { location.hash = to === "models" ? "#/help" : "#/safety"; };
let healthBusy = $state(false);
let healthSaid = $state("");
let healthTurn = 0;
/** Every check again, with the model this time (it can take a few seconds to answer). */
async function checkHealth() {
  const turn = ++healthTurn;
  healthBusy = true;
  healthSaid = "";
  const d = await jget("/api/v1/safety/doctor");
  if (turn !== healthTurn) return;
  if (d?.doctor?.length) {
    doctor = d.doctor;
    healthSaid = `Checked at ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}.`;
  } else healthSaid = "The checks could not run. Try again in a moment.";
  healthBusy = false;
}

// A report to share when something goes wrong: shown first, saved by the person.
let report = $state<any>(null);
let reportBusy = $state(false);
let reportSaid = $state("");
async function makeReport() {
  reportBusy = true;
  reportSaid = "";
  report = await jget("/api/v1/safety/report");
  if (!report?.text) { report = null; reportSaid = "The report could not be made."; }
  reportBusy = false;
}
function saveReport() {
  const url = URL.createObjectURL(new Blob([report.text], { type: "text/markdown" }));
  const a = document.createElement("a");
  a.href = url; a.download = report.name || "aura-problem-report.md"; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  reportSaid = "Saved in your downloads folder.";
}
async function copyReport() {
  try { await navigator.clipboard.writeText(report.text); reportSaid = "Copied."; }
  catch { reportSaid = "Copying was blocked. Save the file instead."; }
}
async function doNativeFix() {
  const row = fixRow;
  if (!row || fixBusy) return;
  fixBusy = true;
  try {
    const result = await jpost("/api/v1/safety/selftest", {
      operation: "doctor_fix", name: row.name, confirm: true,
    });
    fixResult = { name: row.name, label: row.label, ...result };
    fixRow = null;
    if (result?.ok === true) await load();
  } finally {
    fixBusy = false;
  }
}

const WHERE: Record<string, string> = {
  keyring: "Kept in this computer's own keychain.",
  vault: "Kept locked with your password.",
  file: "⚠ Kept in a plain file only you can open, because no keychain was found here. A password makes it safer.",
};
const sentence = (text: string) => text ? `${text[0]!.toUpperCase()}${text.slice(1)}.` : "";

let levelFault = $state("");
async function setLevel(level: string) {
  levelFault = "";
  const result = await jpost("/api/v1/options", { key: "assist.level", value: level });
  if (!result?.ok) levelFault = result?.error || "This wasn't changed.";
  await load();
}

let grantBusy = $state(false);
let grantFault = $state("");
async function saveSuggestion(s: any) {
  grantBusy = true;
  grantFault = "";
  try {
    const result = await jpost("/api/v1/safety/grants/allow", { grade: s.grade, tool: s.tool, target: s.target });
    if (!result?.ok) grantFault = result?.error || "This wasn't saved.";
    await load();
  } finally { grantBusy = false; }
}

let boxAsk = $state(false);
let boxBusy = $state(false);
let boxFault = $state("");
async function getSafeBox() {
  boxAsk = false;
  boxBusy = true;
  boxFault = "";
  try {
    const result = await jpost("/api/v1/safety/safe-box", { confirm: true });
    if (!result?.ok) boxFault = result?.error || "The safe box could not be fetched.";
    await load();
  } catch {
    boxFault = "Couldn't reach Aura. Try again.";
  } finally { boxBusy = false; }
}

let keyReplace = $state("");
async function setKey(name: string, replace = false) {
  const value = newValue.key_val;
  if (keyBusy) return;
  keyFault = !name?.trim() ? "Give the key a name, like BRAVE_API_KEY." : !value ? "Type or paste the key first." : "";
  if (keyFault) return;
  keyBusy = true;
  keyFault = "";
  try {
    const r = await fetchApi("/api/v1/safety/key", {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify(replace ? { name, value, replace } : { name, value }),
    });
    const data = await r.json().catch(() => ({}));
    if (data?.exists) { keyReplace = name.trim(); return; }
    if (!r.ok || data?.ok === false) {
      keyFault = data?.error || `couldn't store the key (request failed: ${r.status})`;
      return;
    }
    // Only a confirmed store may discard the sensitive input. Other jpost
    // callers keep their existing behavior; this route needs its full refusal.
    newValue.key_val = "";
    await load();
  } catch {
    keyFault = "couldn't reach Aura — the key wasn't stored. Try again when the engine is reachable.";
  } finally {
    keyBusy = false;
  }
}

let keyRem = $state<{ name: string; label?: string } | null>(null);
let vaultPassword = $state("");
let vaultAgain = $state("");
let vaultOp = $state<"lock" | "unlock" | null>(null);
let vaultBusy = $state(false);
let vaultFault = $state("");
function reviewKeystoreChange(op: "lock" | "unlock") {
  vaultFault = "";
  if (!vaultPassword) {
    vaultFault = "enter the vault password first";
    return;
  }
  if (op === "lock" && vaultPassword.length < 8) {
    vaultFault = "use at least 8 characters for the vault password";
    return;
  }
  if (op === "lock" && vaultPassword !== vaultAgain) {
    vaultFault = "the two vault passwords do not match";
    return;
  }
  vaultOp = op;
}
async function confirmKeystoreChange() {
  const op = vaultOp;
  vaultOp = null;
  if (!op || vaultBusy) return;
  vaultBusy = true;
  vaultFault = "";
  try {
    const result = await jpost("/api/v1/safety/keystore", {
      op, password: vaultPassword,
    });
    if (!result?.ok) {
      vaultFault = result?.error || "the key store backend could not be changed";
      return;
    }
    vaultPassword = "";
    vaultAgain = "";
    await load();
  } catch {
    vaultFault = "couldn't reach Aura — the key store was not changed";
  } finally {
    vaultBusy = false;
  }
}

let authView = $state<any>(null);
let authBusy = $state(false);
let authFault = $state("");
async function showCredentials() {
  if (authBusy) return;
  authBusy = true;
  authFault = "";
  try {
    const result = await jget("/api/v1/safety/auth");
    if (!result?.ok) {
      authFault = result?.error || "the credential inventory could not be read";
      return;
    }
    authView = result.auth;
  } catch {
    authFault = "couldn't reach Aura — the credential inventory was not read";
  } finally {
    authBusy = false;
  }
}

async function doKeyRemove() {
  const name = keyRem?.name;
  keyRem = null;
  if (!name || keyBusy) return;
  keyBusy = true;
  keyFault = "";
  try {
    const result = await jpost("/api/v1/safety/key", { name, op: "delete" });
    if (!result?.ok) {
      keyFault = result?.error || "the key could not be removed";
      return;
    }
    await load();
  } catch {
    keyFault = "couldn't reach Aura — the key was not removed";
  } finally {
    keyBusy = false;
  }
}

// grants: revoke runs only after the yes-card (it unsaves a permission).
let revokeId = $state<string | null>(null);
async function doRevoke() {
  if (!revokeId) return;
  await jpost("/api/v1/safety/grants/revoke", { id: revokeId });
  revokeId = null;
  await load();
}

// allowed websites: add posts straight away; remove needs the yes-card
// (removal narrows what the project may reach).
let siteInput = $state("");
let siteRem = $state<string | null>(null);
let siteBusy = $state(false);
let siteFault = $state("");
async function addSite() {
  const host = siteInput.trim();
  if (siteBusy) return;
  siteFault = host ? "" : "Type an address first, like example.com.";
  if (!host) return;
  siteBusy = true;
  try {
    const result = await jpost("/api/v1/safety/sites/add", { host });
    if (!result?.ok) { siteFault = result?.error || "This wasn't added."; return; }
    siteInput = "";
    await load();
  } catch {
    siteFault = "Couldn't reach Aura. This wasn't added.";
  } finally { siteBusy = false; }
}
async function setWebAll(on: boolean) {
  siteBusy = true;
  siteFault = "";
  try {
    const result = await jpost("/api/v1/safety/sites/all", { on });
    if (!result?.ok) siteFault = result?.error || "This wasn't changed.";
    await load();
  } finally { siteBusy = false; }
}
async function doSiteRemove() {
  if (!siteRem) return;
  await jpost("/api/v1/safety/sites/remove", { host: siteRem });
  siteRem = null;
  await load();
}

let loginForm = $state({ site: "", user: "", password: "", totp: "" });
let loginRem = $state<{ site: string; user: string } | null>(null);
let loginBusy = $state(false);
let loginFault = $state("");
async function addSiteLogin() {
  if (loginBusy) return;
  loginFault = "";
  if (!loginForm.site.trim() || !loginForm.user.trim() || !loginForm.password) {
    loginFault = "site, user and password are needed";
    return;
  }
  loginBusy = true;
  try {
    const body: Record<string, string> = {
      site: loginForm.site.trim(), user: loginForm.user.trim(), password: loginForm.password,
    };
    if (loginForm.totp) body.totp = loginForm.totp;
    const result = await jpost("/api/v1/safety/site-logins/add", body);
    if (!result?.ok) {
      loginFault = result?.error || "the site login could not be stored";
      return;
    }
    loginForm = { site: "", user: "", password: "", totp: "" };
    await load();
  } catch {
    loginFault = "couldn't reach Aura — the site login was not stored";
  } finally {
    loginBusy = false;
  }
}
async function doSiteLoginRemove() {
  const login = loginRem;
  loginRem = null;
  if (!login || loginBusy) return;
  loginBusy = true;
  loginFault = "";
  try {
    const result = await jpost("/api/v1/safety/site-logins/remove", login);
    if (!result?.ok) {
      loginFault = result?.error || "the site login could not be removed";
      return;
    }
    await load();
  } catch {
    loginFault = "couldn't reach Aura — the site login was not removed";
  } finally {
    loginBusy = false;
  }
}

let outPath = $state("");
let outRes = $state<any>(null);
let outRem = $state<string | null>(null);
let outBusy = $state(false);
async function addOutside(usePicker = false) {
  const path = outPath.trim();
  if (outBusy || (!usePicker && !path)) return;
  outBusy = true;
  try {
    const r = await jpost("/api/v1/safety/outside/add", usePicker ? {} : { path });
    outRes = {
      allowed: !!r?.allowed, reason: r?.reason ?? "", err: r?.error ?? "",
      cancelled: !!r?.cancelled, saved: !!r?.ok,
    };
    if (r?.ok) {
      outPath = "";
      await load();
    }
  } finally {
    outBusy = false;
  }
}
async function doOutsideRemove() {
  const path = outRem;
  outRem = null;
  if (!path || outBusy) return;
  outBusy = true;
  try {
    const r = await jpost("/api/v1/safety/outside/remove", { path });
    outRes = { saved: false, removed: !!r?.ok, err: r?.error ?? "",
               reason: r?.ok ? "" : (r?.note ?? "") };
    await load();
  } finally {
    outBusy = false;
  }
}

// the engine selftest: the button runs behind a confirm card (the real
// checks can take a while), then the result rows render.
let selftestConfirm = $state(false);
let selftestBusy = $state(false);
let selftestOut = $state<any>(null);
async function runSelftest() {
  selftestConfirm = false;
  selftestBusy = true;
  selftestOut = await jpost("/api/v1/safety/selftest", {});
  selftestBusy = false;
}

let importCands = $state<any[]>([]);

// chat apps and phone: shared native gateway delivery and approval
// sessions. Every setup/test/removal/decision passes a visible review card.
let channels = $state<any[]>([]);
let chanMeta = $state<any>(null);
let phoneApprovals = $state<any[]>([]);
let chanKind = $state("telegram");
const CHAN_NAMES: Record<string, string> = { telegram: "Telegram", discord: "Discord", slack: "Slack",
  webhook: "Another service", outbox: "Unsent messages" };
const chanName = (kind: string) => CHAN_NAMES[kind] ?? kind;
const CHAN_HELP: Record<string, string> = {
  telegram: "In Telegram, open @BotFather, send /newbot and copy the token it gives you. Then send any message to your new bot, so Aura can find your chat.",
  discord: "In Discord: the channel's settings, Integrations, Webhooks, New webhook. Copy its address.",
  slack: "At api.slack.com/apps make an app, turn on Incoming Webhooks and add one to a channel. Copy its address.",
  webhook: "The web address that should receive the messages.",
};
let chanUrl = $state("");
let chanSecret = $state("");
let chanChatId = $state("");
let chanRes = $state<any>(null);
let chanPending = $state<{ operation: "setup" | "test" | "remove"; kind: string; body: any } | null>(null);
let chanBusy = $state(false);
let chanWho = $state("");
/** The chat of the newest message the bot got, then the card. */
async function findTelegramChat() {
  chanBusy = true;
  chanRes = null;
  let found: any = null;
  try { found = await jpost("/api/v1/channels/telegram-chat", { secret: chanSecret }); }
  catch { found = { ok: false, error: "couldn't reach Aura" }; }
  finally { chanBusy = false; }
  if (found?.ok && found.chat_id) {
    chanChatId = String(found.chat_id);
    chanWho = found.name ?? "";
    reviewChannelSetup();
  } else chanRes = { ok: false, error: `Aura couldn't find your chat: ${found?.error || "no answer"}. Send your bot a message in Telegram and try again.` };
}
function reviewChannelSetup() {
  if (chanBusy) return;
  const kind = chanKind;
  if (kind !== "telegram" && kind !== "outbox" && !chanUrl.trim()) {
    chanRes = { ok: false, error: "Paste the address first." };
    return;
  }
  if (kind === "telegram" && !chanSecret) {
    chanRes = { ok: false, error: "Paste the bot's token first." };
    return;
  }
  if (kind === "telegram" && !chanChatId.trim()) { void findTelegramChat(); return; }
  const body: any = { kind, confirm: true };
  if (kind === "telegram") {
    body.secret = chanSecret;
    body.chat_id = chanChatId.trim();
  } else if (kind !== "outbox") body.url = chanUrl.trim();
  chanPending = { operation: "setup", kind, body };
}
function reviewChannelTest(kind: string) {
  if (!chanBusy) chanPending = { operation: "test", kind, body: { kind, confirm: true } };
}
function reviewChannelRemoval(kind: string) {
  if (!chanBusy) chanPending = { operation: "remove", kind, body: { kind, confirm: true } };
}
async function confirmChannelAction() {
  const pending = chanPending;
  chanPending = null;
  if (!pending || chanBusy) return;
  chanBusy = true;
  try {
    const route = pending.operation === "setup" ? "/api/v1/channels"
      : pending.operation === "test" ? "/api/v1/channels/test" : "/api/v1/channels/delete";
    const result = await jpost(route, pending.body);
    chanRes = { ...result, operation: pending.operation, kind: pending.kind };
    if (result?.ok) {
      if (pending.operation === "setup") {
        chanSecret = ""; chanChatId = ""; chanWho = "";
        if (pending.kind !== "telegram") chanUrl = "";
      }
      if (pending.operation !== "test") await load();
    }
  } catch {
    chanRes = { ok: false, operation: pending.operation, kind: pending.kind,
      error: "couldn't reach Aura — the chat app setup was not changed" };
  } finally {
    chanBusy = false;
  }
}

let phonePending = $state<{ approval: any; decision: "approve" | "deny" } | null>(null);
let phoneBusy = $state(false);
let phoneRes = $state<any>(null);
function reviewPhoneDecision(approval: any, decision: "approve" | "deny") {
  if (!phoneBusy) phonePending = { approval, decision };
}
async function confirmPhoneDecision() {
  const pending = phonePending;
  phonePending = null;
  if (!pending || phoneBusy) return;
  phoneBusy = true;
  try {
    const result = await jpost(
      `/api/v1/channels/phone/approvals/${encodeURIComponent(pending.approval.id)}`,
      { decision: pending.decision, confirm: true });
    phoneRes = result;
    if (result?.ok) await load();
  } catch {
    phoneRes = { ok: false, error: "couldn't reach Aura — your answer was not saved" };
  } finally {
    phoneBusy = false;
  }
}

// palette-only native diagnostics and confirmed developer workflows.
let dev = $state<any>(null);
let devRegress = $state<any>(null);
let devEval = $state<any>(null);
let devOutcome = $state<any>(null);
let devPending = $state<any>(null);
let devBusy = $state(false);
let devFault = $state("");
let devStep = $state("");
let regressName = $state("");
let regressTask = $state("");
let evalSelected = $state<string[]>([]);
let evalBefore = $state("");
let evalAfter = $state("");

function reviewRegressRecord() {
  devFault = "";
  if (!regressName.trim() || !regressTask.trim()) {
    devFault = "Give the recording a name and task.";
    return;
  }
  devPending = { kind: "record", name: regressName.trim(), task: regressTask.trim() };
}
function reviewRegressRun(name: string) {
  devFault = "";
  devPending = { kind: "regress-run", name };
}
function reviewTrainingExport() {
  devFault = "";
  devPending = { kind: "training-export", name: "trajectories.jsonl" };
}
function selectedEvalTasks(): string[] {
  if (evalSelected.length) return [...evalSelected];
  devFault = "Pick at least one test. The full set never starts by itself.";
  return [];
}
async function checkEval() {
  if (devBusy) return;
  const tasks = selectedEvalTasks();
  if (!tasks.length) return;
  devBusy = true;
  devFault = "";
  devStep = "";
  try {
    const rows: any[] = [];
    let failed = "";
    for (const [at, task] of tasks.entries()) {
      devStep = `Checking test ${at + 1} of ${tasks.length}…`;
      const one = await jpost("/api/v1/dev/eval/check", { tasks: [task] });
      if (one?.error) { failed = one.error; break; }
      rows.push(...(one?.rows ?? []));
    }
    const good = rows.filter((row) => row.ok).length;
    devOutcome = { kind: "eval-check", error: failed, rows,
      summary: failed && !rows.length ? "" : `${good} of ${rows.length} tests are fine` };
    if (devOutcome?.error) devFault = devOutcome.error;
  } catch (error) {
    devOutcome = null;
    devFault = error instanceof Error ? error.message : "The test checker could not finish.";
  } finally {
    devBusy = false;
    devStep = "";
  }
}
function reviewEvalRun() {
  const tasks = selectedEvalTasks();
  if (tasks.length) devPending = { kind: "eval-run", tasks };
}
async function compareEval() {
  if (devBusy) return;
  if (!evalBefore || !evalAfter) {
    devFault = "Choose two saved results to compare.";
    return;
  }
  devBusy = true;
  devFault = "";
  try {
    devOutcome = { kind: "eval-compare", ...await jpost("/api/v1/dev/eval/compare", {
      before: evalBefore, after: evalAfter }) };
    if (devOutcome?.error) devFault = devOutcome.error;
  } catch (error) {
    devOutcome = null;
    devFault = error instanceof Error ? error.message : "The comparison could not finish.";
  } finally {
    devBusy = false;
  }
}
async function confirmDeveloperAction() {
  if (devBusy || !devPending) return;
  const pending = devPending;
  devPending = null;
  devBusy = true;
  devFault = "";
  try {
    if (pending.kind === "record") {
      devOutcome = { kind: "record", ...await jpost("/api/v1/dev/regress/record", {
        name: pending.name, task: pending.task, confirm: true }) };
      devRegress = await jget("/api/v1/dev/regress");
    } else if (pending.kind === "regress-run") {
      devOutcome = { kind: "regress-run", ...await jpost("/api/v1/dev/regress/run", {
        names: [pending.name], confirm: true }) };
    } else if (pending.kind === "training-export") {
      devOutcome = { kind: "training-export", ...await jpost("/api/v1/dev/training/export", {
        confirm: true }) };
    } else if (pending.kind === "eval-run") {
      devOutcome = { kind: "eval-run", ...await jpost("/api/v1/dev/eval/run", {
        tasks: pending.tasks, confirm: true }) };
      devEval = await jget("/api/v1/dev/eval");
    }
    if (devOutcome?.error) devFault = devOutcome.error;
  } catch (error) {
    devOutcome = null;
    devFault = error instanceof Error ? error.message : "That action could not finish.";
  } finally {
    devBusy = false;
  }
}
function fmtUp(s: number): string {
  if (s < 90) return `${Math.round(s)}s`;
  if (s < 3600) return `${Math.round(s / 60)}min`;
  return `${(s / 3600).toFixed(1)}h`;
}
function fmtNum(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toLocaleString() : "N/A";
}
</script>

{#snippet modelCard(m: any)}
        <article class="orow" aria-label={`model card ${m.name}`}>
          <div class="ohead"><span class="okey">{m.model || "no model chosen yet"}</span>
            {#if m.default ?? (m.id || m.name) === currentModel}<span class="bdg on">used for new chats</span>{/if}
            {#if inThisChat(m)}<span class="bdg on">used in this chat</span>{/if}</div>
          <div class="sm">{m.name} · {runsWhere(m)}{m.context ? ` · reads ${Number(m.context).toLocaleString()} tokens at once (${m.ctx_source ?? "saved"})` : ""}</div>
          <!-- Only what is known: a server's own words, or a check Aura ran. -->
          {#if m.tools != null || m.thinking != null || m.vision != null || m.edit_form}
          <div class="badges" role="group" aria-label="model abilities">
            {#if m.tools != null}<span class="bdg {m.tools ? "on" : ""}">{m.tools ? "tools ✓" : "tools ✗"}</span>{/if}
            {#if m.thinking != null}<span class="bdg {m.thinking ? "on" : ""}">{m.thinking ? "thinking ✓" : "thinking ✗"}</span>{/if}
            {#if m.vision != null}<span class="bdg {m.vision ? "on" : ""}">{m.vision ? "pictures ✓" : "pictures ✗"}</span>{/if}
            {#if m.edit_form}<span class="bdg">edit: {typeof m.edit_form === "object" ? (m.edit_form.choice ?? "measured") : m.edit_form}</span>{/if}
          </div>
          {/if}
          {#if m.model}
          <div class="nk">
            {#if ui.currentChatId && !inThisChat(m)}<button class="sk" onclick={() => useRow = { id: m.id || m.name, scope: "chat" }}>Use in this chat</button>{/if}
            {#if !(m.default ?? (m.id || m.name) === currentModel)}<button class="sk" onclick={() => useRow = { id: m.id || m.name, scope: "default" }}>Use for new chats</button>{/if}
            <button class="sk" onclick={() => void testModel(m.id || m.name)}>Test</button>
          </div>
          <details class="fold">
            <summary class="sm">More</summary>
          <div class="sm">{modelTested(m.last_tested)}{m.tokens_today == null ? "" : ` · ${Number(m.tokens_today).toLocaleString()} tokens today`}</div>
          <div class="sm">{m.key_status === "stored" ? `key: ${m.credential_location}` : m.key_status === "not required" ? "needs no key" : "no key saved"}
            · <a href="#/safety/keys" aria-label={`open Safety Keys for ${m.name}`}>Safety and keys</a></div>
          <div class="nk">
            <input class="oin mono" placeholder={m.price ? `$${m.price.in}/in` : "$ / million in"}
                   aria-label={`input price for ${m.name}`}
                   onkeydown={(e) => { if (e.key === "Enter") reviewPrice(m); }}
                   bind:value={priceForm[m.key + ":in"]} />
            <input class="oin mono" placeholder={m.price ? `$${m.price.out}/out` : "$ / million out"}
                   aria-label={`output price for ${m.name}`}
                   onkeydown={(e) => { if (e.key === "Enter") reviewPrice(m); }}
                   bind:value={priceForm[m.key + ":out"]} />
            <button class="sk" onclick={() => reviewPrice(m)}>Set the price</button>
          </div>
          <div class="nk">
            <button class="sk" aria-label={`Maker's settings — maker settings ${m.id || m.name}`}
                    onclick={() => void reviewMaker(m)}>Maker's settings</button>
            <button class="sk" aria-label={`Use as helper — use helper ${m.id || m.name}`}
                    onclick={() => helperConfirm = { id: m.id || m.name, name: m.name }}>Use as helper</button>
            <button class="sk" aria-label={`check helper ${m.id || m.name}`}
                    onclick={() => void reviewHelperTest(m)}>Check helper</button>
          </div>
          </details>
          {/if}
        </article>
{/snippet}

{#snippet optionRows(rows: Opt[])}
  {#each rows as o (o.key)}<OptionRow {o} onset={setRow} />{/each}
{/snippet}

{#if view === "settings"}
  <div class="pg">
    <div class="findrow top">
      <input class="oin" type="search" bind:value={optQ} oninput={onFind}
             placeholder="Search settings" aria-label="find an option" />
      {#if searching}
        <button class="sk" onclick={() => { optQ = ""; findOrder = []; }}>Clear</button>
      {/if}
      <button class="sk ubtn" onclick={() => { undoSaid = ""; undoConfirm = true; }}>Undo last change</button>
    </div>
    {#if undoSaid}<div class="sm" role="status">{undoSaid}</div>{/if}
    {#if undoConfirm}
      <div class="ecard" use:ask role="alertdialog" aria-label="undo the last change">
        <div class="etitle">Undo the last change?</div>
        <div class="sm">This undoes your last option change. Nothing else changes.</div>
        <div class="ebtns">
          <button class="accb" onclick={() => { undoConfirm = false; void doUndo(); }}>Yes — undo</button>
          <button class="dis" onclick={() => undoConfirm = false}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if optionFault}<div class="sm" role="alert">{optionFault}</div>{/if}
    {#if searching}
      {#if shown.length}<div class="sec" role="region" aria-label="settings found">{@render optionRows(shown)}</div>{/if}
      {#if !shown.length && !featuresShown.length}
        <div class="sec"><span class="sm">nothing matches “{optQ.trim()}” — fewer words help</span></div>
      {/if}
    {:else}
      {#each GROUPS as g (g.id)}
        {@const rows = pickRows(g.keys)}
        {#if rows.length}
          <div class="sec" role="region" aria-label={g.label}><div class="lab">{g.label}</div>{@render optionRows(rows)}
            {#if g.id === "desktop" && notifyBlocked && ui.notify !== "off"}
              <div class="sm">Your browser blocks notifications from Aura. Allow them in the browser's own settings for this page.</div>
            {/if}
          </div>
        {/if}
      {/each}
    {/if}
    {#if featuresShown.length}
      <div class="sec" role="region" aria-label="Features">
        <div class="lab">Checks on Aura's work</div>
        {#each featuresShown as feature}
          <div class="orow" data-settings-feature={feature.name}>
            <div class="ohead">
              <span class="okey">{featureWords(feature.name)}</span>
              <button class="tgl" aria-label={`${feature.on ? "on" : "off"} — turn ${feature.name} ${feature.on ? "off" : "on"}`}
                      aria-pressed={feature.on} disabled={featureBusy}
                      onclick={() => setOpt(`features.${feature.name}`, feature.on ? "off" : "on")}>
                {feature.on ? "on" : "off"}
              </button>
            </div>
            <div class="oabout">{feature.meaning}</div>
          </div>
        {/each}
        {#if !searching}
        <div class="lab space">Ready-made sets — each one replaces the switches above</div>
        {#each featurePresets as preset}
          <div class="orow setrow">
            <button class={preset.active ? "accb" : "dis"} aria-label={`${preset.name}${preset.active ? " — in use" : ""} — use ${preset.name} features preset`}
                    disabled={featureBusy} onclick={() => { featureResult = null; pendingPreset = preset.name; }}>
              {preset.name}{preset.active ? " — in use" : ""}
            </button>
            <span class="sm">{presetWords(preset.features)}</span>
          </div>
        {/each}
        {/if}
        {#if featureResult?.message}<div class="sm" role="status">{featureResult.message}</div>{/if}
        {#if featureResult?.error}<div class="sm" role="alert">{featureResult.error}</div>{/if}
        {#if pendingPreset}
          <div class="ecard" use:ask role="alertdialog" aria-label="review features preset">
            <div class="etitle">Use the {pendingPreset} set?</div>
            <div class="sm">This replaces your feature switches. Safety does not change.</div>
            <div class="ebtns">
              <button class="accb" aria-label="confirm features preset" disabled={featureBusy} onclick={confirmPreset}>Use this set</button>
              <button class="dis" aria-label="cancel features preset" disabled={featureBusy}
                      onclick={() => pendingPreset = null}>Cancel</button>
            </div>
          </div>
        {/if}
      </div>
    {/if}
    {#if !searching}
    <div class="sec" role="region" aria-label="Updates">
      <div class="lab">Updates</div>
      {#if !updates}
        <span class="sm">Aura couldn't read its own version.</span>
      {:else}
        <div class="nk between">
          <span>Aura {updates.current ?? "?"}{#if updates.latest && updates.newer} · <b>{updates.latest} is out</b>{/if}</span>
          <span class="nk">
            <button class="sk" aria-label="check for updates" disabled={updateBusy} onclick={reviewUpdate}>
              {updateBusy ? "Looking…" : "Look for a new version"}</button>
            {#if updates.can_update && updates.rollback}
              <button class="sk" aria-label="review rollback" disabled={updateBusy} onclick={reviewRollback}>
                Go back to {updates.rollback}</button>
            {/if}
          </span>
        </div>
        {#if updates.error}<span class="sm">{updates.error}</span>{/if}
        {#if !updates.can_update && updates.newer}
          <span class="sm">{updates.how_to} <a class="inlink" href={updates.page} target="_blank" rel="noreferrer">Open the download page</a></span>
        {/if}
      {/if}
      {#if pendingUpdate}
        <div class="ecard" use:ask role="alertdialog" aria-label="update Aura preview">
          <div class="etitle">{pendingUpdate.operation === "rollback" ? "Roll back" : "Update"} Aura to {pendingUpdate.latest}?</div>
          <div class="sm">Aura checks that the download is the published one. Nothing changes until you say yes.</div>
          <div class="ebtns">
            <button class="accb" aria-label={pendingUpdate.operation === "rollback" ? "confirm rollback" : "confirm update"}
                    disabled={updateBusy} onclick={confirmUpdate}>{pendingUpdate.operation === "rollback" ? "Roll back" : "Update"}</button>
            <button class="dis" aria-label="cancel update" disabled={updateBusy} onclick={() => { pendingUpdate = null; }}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if updateResult}
        <div class="sm" role="status">{updateResult.text}</div>
        {#if updateResult.restart}<div class="sm">Restart Aura to use the changed installation.</div>{/if}
      {/if}
      {@render optionRows(pickRows(UPDATE_KEYS))}
    </div>
    {#if fineRows.length}
      <details class="sec fold"><summary class="lab">Fine tuning <span class="sm">most people never need these</span></summary>
        {@render optionRows(fineRows)}</details>
    {/if}
    {#if pickRows(TERMINAL_KEYS).length || statusLine.available.length}
      <details class="sec fold"><summary class="lab">Only in the terminal <span class="sm">these change nothing in this app</span></summary>
        {@render optionRows(pickRows(TERMINAL_KEYS))}
        {#if statusLine.available.length}
          <div class="lab space">What the terminal's bottom line shows</div>
          <div class="nk" role="group" aria-label="terminal status line items">
            {#each statusLine.available as item}
              <label class="tick">
                <input type="checkbox" aria-label={`status line ${item}`}
                       checked={statusLine.active.includes(item)} disabled={statusBusy}
                       onchange={(e) => setStatusLinePart(item, e.currentTarget.checked, e.currentTarget)} />
                {item}
              </label>
            {/each}
          </div>
        {/if}
      </details>
    {/if}
    {#if licences.length}
      <details class="sec fold"><summary class="lab">Licences <span class="sm">the parts Aura is made of</span></summary>
        <table class="plain" aria-label="licences"><tbody>
          {#each licences.slice(0, 200) as l}
            <tr><th scope="row">{l.name}</th><td>{l.version}</td><td>{l.licence === "?" ? "not stated" : l.licence}</td></tr>
          {/each}
        </tbody></table>
      </details>
    {/if}
    {/if}
  </div>

{:else if view === "safety"}
  <div class="pg">
    {#if shows("safety")}
    <div class="sec">
      <div class="lab">How much Aura asks</div>
      <div class="sm">For new chats. Change one chat with <code>/mode</code> or Shift+Tab.</div>
      <div class="levels" role="radiogroup" aria-label="how much Aura asks">
        {#each safety?.assist?.levels ?? [] as level (level.id)}
          <label class="level" class:on={safety.assist.level === level.id}>
            <input type="radio" name={`ask-level-${pane}`} value={level.id} checked={safety.assist.level === level.id}
                   onchange={() => void setLevel(level.id)} />
            <span><span class="okey">{level.name}</span><span class="sm">{sentence(level.about)}</span></span>
          </label>
        {:else}
          <div class="sm">loading…</div>
        {/each}
      </div>
      {#if levelFault}<div class="keyfault" role="alert">{levelFault}</div>{/if}
    </div>
    <div class="sec">
      <div class="lab">Saved permissions — Aura does these without asking</div>
      <div class="sm">They count when Aura asks before every change.</div>
      {#each grants as g}
        <div class="orow">
          <div class="ohead">
            <span class="okey">{g.words || `${g.tool} → ${g.target}`}</span>
            <button class="sk" onclick={() => revokeId = g.id} aria-label={`revoke ${g.id}`}>Revoke</button>
          </div>
          <span class="sm">{g.scope === "project" ? "in this project" : g.scope}{g.expires ? ` · ends ${new Date(g.expires * 1000).toLocaleString()}` : ""}</span>
        </div>
      {:else}
        <div class="sm">none saved</div>
      {/each}
      <div class="lab space">Suggestions — things you often allow</div>
      {#each suggestions as s}
        <div class="orow">
          <div class="ohead">
            <span class="okey">{s.words || `${s.tool} → ${s.target}`}</span>
            <button class="sk" disabled={grantBusy} onclick={() => void saveSuggestion(s)}
                    aria-label={`don't ask again: ${s.words || s.target}`}>Don't ask again</button>
          </div>
          <span class="sm">you said yes {s.yes} times</span>
        </div>
      {:else}
        <div class="sm">none yet</div>
      {/each}
      {#if grantFault}<div class="keyfault" role="alert">{grantFault}</div>{/if}
    </div>
    <div class="sec">
      <div class="lab">Websites this project may reach</div>
      <div class="orow">
        <label class="ohead"><input type="checkbox" checked={safety?.allowed?.web_all ?? true} disabled={!safety || siteBusy}
               onchange={(e) => void setWebAll(e.currentTarget.checked)} aria-label="any public website" />
          <span class="okey">Any public website</span></label>
        <span class="sm">{safety?.allowed?.web_all === false
          ? "Off: Aura reaches only the addresses in this list."
          : "On. The list is for other addresses, such as this computer or your own network."}</span>
      </div>
      {#each (safety?.allowed?.domains ?? []).concat(safety?.allowed?.hosts ?? []) as host}
        <div class="orow">
          <div class="ohead">
            <span class="okey mono">{host}</span>
            <button class="sk" onclick={() => siteRem = host} aria-label={`remove ${host}`}>Remove</button>
          </div>
        </div>
      {:else}
        <div class="sm">nothing added</div>
      {/each}
      <div class="nk">
        <input class="oin mono" bind:value={siteInput} placeholder="example.com" aria-label="allowed website host" />
        <button class="accb" onclick={addSite} disabled={siteBusy}>Allow</button>
        <button class="sk" onclick={() => void showProxy()}>Website filter for commands</button>
      </div>
      {#if siteFault}<div class="keyfault" role="alert">{siteFault}</div>{/if}
      {#if proxyState}
        <div class="ecard" role={proxyState.ok === false ? "alert" : "status"}>
          <div class="etitle">Website filter for commands</div>
          {#if proxyState.error}
            <div class="efix">⚠ {proxyState.error}</div>
          {/if}
          {#if proxyState.running}
            <div class="efix">On{proxyState.refused?.length ? `. It stopped: ${proxyState.refused.join(", ")}` : ". It hasn't stopped anything yet."}</div>
          {:else}
            <div class="efix">{proxyState.note || "not recorded"}</div>
          {/if}
          <div class="ebtns">
            <button class="accb" aria-label={`turn scope proxy ${proxyState.running ? "off" : "on"}`}
                    disabled={proxyBusy} onclick={() => proxyConfirm = !proxyState.running}>
              Turn {proxyState.running ? "off" : "on"}
            </button>
            <button class="dis" onclick={() => proxyState = null}>Close</button>
          </div>
        </div>
      {/if}
      {#if proxyConfirm !== null}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm scope proxy change">
          <div class="etitle">Turn the website filter {proxyConfirm ? "on" : "off"}?</div>
          <div class="sm">{proxyConfirm
            ? "Commands in the safe box then reach only the websites allowed above."
            : "It starts again by itself with the next command that runs in the safe box."}</div>
          <div class="ebtns">
            <button class="accb" disabled={proxyBusy} onclick={() => void confirmProxyChange(proxyConfirm!)}>
              Yes — turn {proxyConfirm ? "on" : "off"}
            </button>
            <button class="dis" disabled={proxyBusy} onclick={() => proxyConfirm = null}>Cancel</button>
          </div>
        </div>
      {/if}
    </div>
    <div class="sec">
      <details class="fold">
        <summary class="lab">Protected files{protFiles.length ? ` (${protFiles.length})` : ""} — Aura's tools never write these</summary>
        {#each protFiles as f}
          <div class="orow"><span class="okey mono">{f.name}</span><span class="sm">{f.kind} — {f.why}</span></div>
        {:else}
          <div class="sm">loading…</div>
        {/each}
      </details>
      <div class="lab space">Folders outside the project — saved for this project</div>
      {#each safety?.outside ?? [] as folder}
        <div class="orow">
          <div class="ohead">
            <span class="okey mono">{folder}</span>
            <button class="sk" onclick={() => outRem = folder} aria-label={`remove outside folder ${folder}`}>Remove</button>
          </div>
        </div>
      {:else}
        <div class="sm">none saved — Aura asks before using any other folder</div>
      {/each}
      <div class="sm">Choose opens your computer's folder window. Folders with keys, and the computer's own system folders, are refused.</div>
      <div class="nk">
        <input class="oin mono" bind:value={outPath} placeholder="a folder, like D:\\Photos" aria-label="outside folder path" />
        <button class="accb" onclick={() => addOutside(false)} disabled={outBusy}>Add path</button>
        <button class="accb" onclick={() => addOutside(true)} disabled={outBusy} aria-label="Choose folder… — choose outside folder">Choose folder…</button>
      </div>
      {#if outRes}
        <div class="orow" role="status">
          {#if outRes.err}<span class="sm">⚠ {outRes.err}</span>
          {:else if outRes.cancelled}<span class="sm">no folder chosen — nothing changed</span>
          {:else if outRes.saved}<span class="sm">✓ saved for this project</span>
          {:else if outRes.removed}<span class="sm">✓ removed from this project</span>
          {:else if outRes.reason}<span class="sm">✗ refused: {outRes.reason}</span>{/if}
        </div>
      {/if}
    </div>
    <div class="sec">
      <div class="lab">Secret protection — keeps your keys and passwords out of results</div>
      {#each secrets?.guards ?? [] as g}
        <div class="orow"><span>{g.armed ? "◉" : "◌"} {guardWords(g.name, g.note)[0]}</span><span class="sm">{g.armed ? guardWords(g.name, g.note)[1] : "off"}</span></div>
      {:else}
        <div class="sm">checking the guards…</div>
      {/each}
    </div>
    <div class="sec">
      <div class="lab">Keys — only the names are shown, never a key itself</div>
      <div class="sm">For services Aura uses, such as web search. A model's key is added with the model, in <a class="inlink" href="#/help">Models</a>.</div>
      {#if safety?.keys_locked}
        <div class="orow"><div class="ohead"><span class="okey">Your keys are locked</span>
          <button class="accb" onclick={() => { ui.keysLocked = true; ui.keysLockAsk = true; }}>Enter password</button></div></div>
      {/if}
      {#each keys as k}
        <div class="orow">
          <div class="ohead">
            <span class="okey mono">{k.label || k.name}</span>
            <button class="sk" onclick={() => keyRem = k} aria-label={`remove key ${k.label || k.name}`}>Remove</button>
          </div>
        </div>
      {:else}
        <div class="sm">no keys saved</div>
      {/each}
      <div class="nk">
        <input class="oin mono" bind:value={newValue.key_name} placeholder="BRAVE_API_KEY" aria-label="key name" />
        <input class="oin mono" type="password" autocomplete="off" bind:value={newValue.key_val} placeholder="the key — shown as dots" aria-label="key value" />
        <button class="accb" onclick={() => setKey(newValue.key_name)} disabled={keyBusy}>Save</button>
      </div>
      {#if keyFault}<div class="keyfault" role="alert">{keyFault}</div>{/if}
      <div class="orow">
        <span class="sm">{WHERE[safety?.keystore_backend] ?? "…"}</span>
        <div class="nk">
          <input class="oin mono" type="password" bind:value={vaultPassword}
                 autocomplete="off" aria-label="vault password" placeholder="password for your keys" />
          {#if safety?.keystore_backend !== "vault"}
            <input class="oin mono" type="password" bind:value={vaultAgain}
                   autocomplete="off" aria-label="vault password again" placeholder="password again" />
            <button class="accb" onclick={() => reviewKeystoreChange("lock")}
                    disabled={vaultBusy} aria-label="Lock with a password — lock key vault">Lock with a password</button>
          {:else}
            <button class="accb" onclick={() => reviewKeystoreChange("unlock")}
                    disabled={vaultBusy} aria-label="Remove the password — unlock key vault">Remove the password</button>
          {/if}
        </div>
        {#if vaultFault}<div class="keyfault" role="alert">{vaultFault}</div>{/if}
      </div>
      <button class="sk" onclick={showCredentials} disabled={authBusy} aria-label={`${authBusy ? "Reading…" : "What credentials do I have?"} — show credentials`}>
        {authBusy ? "Reading…" : "What credentials do I have?"}
      </button>
      {#if authFault}<div class="keyfault" role="alert">{authFault}</div>{/if}
      {#if authView}
        <div class="orow" role="region" aria-label="credential inventory">
          <div class="lab">Credentials — always shown hidden</div>
          {#each Object.entries(authView.env ?? {}) as [name, masked]}
            <span class="sm mono">environment · {name} · {masked}</span>
          {:else}
            <span class="sm">none set on this computer</span>
          {/each}
          {#each Object.entries(authView.profiles ?? {}) as [name, profile]}
            <span class="okey mono">{name}</span>
            <span class="sm">{profile.works ? "works" : profile.needs_key ? "needs an API key" : "unreachable"}
              · {profile.has_key ? `key ${profile.key_masked || "stored (masked)"}` : "no key"}</span>
          {/each}
        </div>
      {/if}
      <div class="lab space">Site logins for the browser — site and user names only</div>
      {#each safety?.sites ?? [] as login}
        <div class="orow">
          <div class="ohead">
            <span class="okey mono">{login.site} · {login.user}</span>
            <button class="sk" onclick={() => loginRem = { site: login.site, user: login.user }}
                    aria-label={`remove site login ${login.site} ${login.user}`}>Remove</button>
          </div>
        </div>
      {:else}
        <div class="sm">no site logins saved</div>
      {/each}
      <div class="nk">
        <input class="oin mono" bind:value={loginForm.site} aria-label="site login address"
               placeholder="https://example.test/login" />
        <input class="oin mono" bind:value={loginForm.user} aria-label="site login user" placeholder="user name" />
      </div>
      <div class="nk">
        <input class="oin mono" type="password" bind:value={loginForm.password} autocomplete="off"
               aria-label="site login password" placeholder="password — dots on screen" />
        <input class="oin mono" type="password" bind:value={loginForm.totp} autocomplete="off"
               aria-label="site login totp" placeholder="one-time-code secret (optional)" />
        <button class="accb" onclick={addSiteLogin} disabled={loginBusy} aria-label="add site login">Save login</button>
      </div>
      {#if loginFault}<div class="keyfault" role="alert">{loginFault}</div>{/if}
    </div>
    {/if}
    {#if shows("advanced")}
    <div class="sec" role="region" aria-label="health">
      <div class="lab">Health — is Aura set up right?</div>
      {#each doctor as d}
        <div class="orow health" data-testid="doctor-finding">
          <span class="ohead"><span class="mark" class:good={d.ok && !d.note} aria-hidden="true">{d.ok ? (d.note ? "!" : "✓") : "⚠"}</span>
            <span class="okey">{d.label || d.name}</span>
            <span class="sr-only">{d.ok ? (d.note ? "worth knowing" : "fine") : "needs attention"}</span></span>
          {#if d.say ?? d.detail}<span class="sm">{d.say ?? d.detail}</span>{/if}
          {#if d.fixable && !d.ok}
            <button class="sk fixbtn" onclick={() => { fixResult = null; fixRow = d; }} aria-label={`Fix this — fix ${d.name}`}>Fix this</button>
          {:else if d.to}
            <button class="sk fixbtn" onclick={() => openCheck(d.to)}>{d.to === "models" ? "Open Models" : "Open Safety and keys"}</button>
          {/if}
        </div>
      {:else}
        <div class="sm">checks are running…</div>
      {/each}
      <div class="ebtns">
        <button class="accb" onclick={checkHealth} disabled={healthBusy}>{healthBusy ? "Checking…" : "Check again"}</button>
        <button class="sk" data-testid="selftest-run" onclick={() => selftestConfirm = true} disabled={selftestBusy}>
          {selftestBusy ? "Testing…" : "Test Aura itself"}</button>
      </div>
      {#if healthSaid}<div class="sm" role="status">{healthSaid}</div>{/if}
      {#if selftestOut}
        <div class="sm" role="status">
          {#if selftestOut.error}⚠ The test could not finish ({selftestOut.error}).
          {:else}{selftestOut.ok ? `✓ All ${selftestOut.checks?.length ?? 0} tests passed` : "⚠ Some tests failed"} in {selftestOut.seconds} seconds.{/if}
        </div>
        <details class="fold" open={!selftestOut.ok}>
          <summary class="sm">What was tested</summary>
          {#each selftestOut.checks ?? [] as c}
            <div class="orow" data-testid="selftest-row">
              <span>{c.ok ? "✓" : "⚠"} {c.name}</span>
              {#if c.detail}<span class="sm mono">{c.detail}</span>{/if}
            </div>
          {/each}
        </details>
      {/if}
      {#if fixResult}
        <div class="orow" data-testid="doctor-fix-result" role="status">
          <span>{fixResult.label ?? fixResult.name}</span>
          {#if fixResult.ok === false}
            <span class="sm" role="alert">⚠ {fixResult.error || "The repair could not be run."}</span>
          {:else if !(fixResult.fixed?.length)}
            <span class="sm">Nothing needed repair. Everything was checked again.</span>
          {/if}
          {#each fixResult.fixed ?? [] as fixed}
            <span class="sm">{String(fixed).replace(/^\w+: (.)/, (_, c) => c.toUpperCase())}</span>
          {/each}
        </div>
      {/if}
    </div>
    {/if}
    {#if loginRem}
      <div class="ecard" use:ask role="alertdialog" aria-label="remove site login confirmation">
        <div class="etitle">Remove the saved login for {loginRem.site}?</div>
        <div class="sm">Aura forgets the password for {loginRem.user}. Your account on the site doesn't change.</div>
        <div class="ebtns">
          <button class="accb" onclick={doSiteLoginRemove} disabled={loginBusy}>Yes — remove</button>
          <button class="dis" onclick={() => loginRem = null}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if vaultOp}
      <div class="ecard" use:ask role="alertdialog" aria-label="keystore change confirmation">
        <div class="etitle">{vaultOp === "lock" ? "Lock your keys with this password?" : "Remove the password from your keys?"}</div>
        <div class="sm">{vaultOp === "lock"
          ? "Aura asks for it once each time it starts, and scheduled jobs can't use your keys until then. If you forget it, the keys are lost."
          : "Your keys move to this computer's own keychain if it has one, otherwise to a file only you can open."}</div>
        <div class="ebtns">
          <button class="accb" onclick={confirmKeystoreChange} disabled={vaultBusy}>Yes — {vaultOp === "lock" ? "lock" : "remove"}</button>
          <button class="dis" onclick={() => vaultOp = null}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if keyRem}
      <div class="ecard" use:ask role="alertdialog" aria-label="remove key confirmation">
        <div class="etitle">Remove {keyRem.label || keyRem.name}?</div>
        <div class="sm">Aura forgets this key. What uses it stops working until you add it again.</div>
        <div class="ebtns">
          <button class="accb" onclick={doKeyRemove} disabled={keyBusy}>Yes — remove</button>
          <button class="dis" onclick={() => keyRem = null}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if keyReplace}
      <div class="ecard" use:ask role="alertdialog" aria-label="replace key confirmation">
        <div class="etitle">Replace {keyReplace}?</div>
        <div class="sm">A key with this name is already saved. The new one takes its place.</div>
        <div class="ebtns">
          <button class="accb" onclick={() => { const n = keyReplace; keyReplace = ""; void setKey(n, true); }}>Yes — replace</button>
          <button class="dis" onclick={() => keyReplace = ""}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if boxAsk}
      <div class="ecard" use:ask role="alertdialog" aria-label="get the safe box">
        <div class="etitle">Get a safe box for commands?</div>
        <div class="sm">Free, from Microsoft, {safety?.safe_box?.size_mb ?? "…"} MB. It is saved in Aura's own folder; nothing is
          installed into Windows. Commands can then change only your project folder.</div>
        <div class="ebtns">
          <button class="accb" onclick={getSafeBox}>Yes — get it</button>
          <button class="dis" onclick={() => boxAsk = false}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if revokeId}
      <div class="ecard" use:ask role="alertdialog" aria-label="revoke the saved permission">
        <div class="etitle">Revoke this saved permission?</div>
        <div class="sm">Its calls will ask again — nothing else moves.</div>
        <div class="ebtns">
          <button class="accb" onclick={doRevoke}>Yes — revoke</button>
          <button class="dis" onclick={() => revokeId = null}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if siteRem}
      <div class="ecard" use:ask role="alertdialog" aria-label="remove the allowed website">
        <div class="etitle">Remove {siteRem} from the allowed sites?</div>
        <div class="sm">Its pages stop being reachable from this project until it is allowed again.</div>
        <div class="ebtns">
          <button class="accb" onclick={doSiteRemove}>Yes — remove</button>
          <button class="dis" onclick={() => siteRem = null}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if outRem}
      <div class="ecard" use:ask role="alertdialog" aria-label="remove the outside folder">
        <div class="etitle">Remove {outRem} from the saved folders?</div>
        <div class="sm">Open chats here will ask again before using that folder. No files move or change.</div>
        <div class="ebtns">
          <button class="accb" onclick={doOutsideRemove}>Yes — remove</button>
          <button class="dis" onclick={() => outRem = null}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if fixRow}
      <div class="ecard" use:ask role="alertdialog" aria-label="doctor fix">
        <div class="etitle">Fix {(fixRow.label || fixRow.name).toLowerCase()}?</div>
        <div class="sm">{fixRow.say ?? fixRow.detail}</div>
        <div class="sm">Aura repairs what it can, then checks everything again. A damaged file is always kept beside the new one.</div>
        <div class="ebtns">
          <button class="accb" onclick={doNativeFix} disabled={fixBusy}>{fixBusy ? "Fixing…" : "Fix it"}</button>
          <button class="dis" onclick={() => fixRow = null} disabled={fixBusy}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if selftestConfirm}
      <div class="ecard" use:ask role="alertdialog" aria-label="run the engine selftest">
        <div class="etitle">Test Aura itself?</div>
        <div class="sm">Aura runs its own checks on this computer, without a model or the internet. It takes about ten seconds and changes nothing of yours.</div>
        <div class="ebtns">
          <button class="accb" onclick={runSelftest}>Start the test</button>
          <button class="dis" onclick={() => selftestConfirm = false}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if shows("safety")}
    <div class="sec">
      <div class="lab">Safe box for commands</div>
      {#if safety?.safe_box?.works}
        <div class="orow"><span class="sm">Commands run in a safe box: they can change only this project and temporary files.</span></div>
      {:else if safety?.safe_box}
        <div class="orow">
          <span class="sm">There is no safe box here: commands run with your own rights and could change files outside this project.
            {safety.safe_box.note}</span>
          {#if safety.safe_box.can_get}
            <div class="nk"><button class="accb" onclick={() => boxAsk = true} disabled={boxBusy}>{boxBusy ? "Getting it…" : "Get the safe box"}</button></div>
          {/if}
        </div>
      {:else}<div class="sm">…</div>{/if}
      {#if boxFault}<div class="keyfault" role="alert">{boxFault}</div>{/if}
    </div>
    {/if}
    {#if shows("advanced")}
    <div class="sec" role="region" aria-label="problem report">
      <div class="lab">Something went wrong? Make a report</div>
      <div class="sm">It lists your version, the checks above and where things failed. It never holds your chats, keys, addresses or folder names, and Aura sends it nowhere.</div>
      {#if report}
        <pre class="sm mono pre" data-testid="problem-report">{report.text}</pre>
        <div class="ebtns">
          <button class="accb" onclick={saveReport}>Save the file</button>
          <button class="sk" onclick={copyReport}>Copy</button>
          {#if report.form}<a class="sk" href={report.form} target="_blank" rel="noopener noreferrer">Open the form on GitHub</a>{/if}
          <button class="dis" onclick={() => { report = null; reportSaid = ""; }}>Close</button>
        </div>
      {:else}
        <div class="ebtns"><button class="sk" onclick={makeReport} disabled={reportBusy}>{reportBusy ? "Making it…" : "Make a report"}</button></div>
      {/if}
      {#if reportSaid}<div class="sm" role="status">{reportSaid}</div>{/if}
    </div>
    <details class="fold sec" data-testid="history">
      <summary class="lab">History — what Aura did in this project ({history.length ? `last ${history.length}` : "nothing yet"})</summary>
      <div data-testid="audit-log-view">
        {#each history as row}
          <div class="hist" class:bad={row.state !== "done"}>
            <span class="when">{row.ts ? new Date(row.ts * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "?"}</span>
            <span>{row.state === "done" ? "✓" : row.state === "stopped" ? "✕" : "⚠"} {toolName(row.call)}{row.target ? ` · ${row.target}` : ""}</span>
            <span class="sm">{row.state === "done" ? row.why : `${row.state}${row.why ? ` — ${row.why}` : ""}`}</span>
          </div>
        {:else}
          <div class="sm">Nothing yet — this fills in as Aura works.</div>
        {/each}
      </div>
      <div class="ebtns"><button class="sk" onclick={verifySafetyAudit} disabled={auditBusy} aria-label={`${auditBusy ? "Checking…" : "Check nothing was altered"} — verify audit and receipts`}>
        {auditBusy ? "Checking…" : "Check nothing was altered"}
      </button></div>
      <div role="status" aria-label="audit verification result" data-testid="audit-verification-result">
        {#if auditCheck?.error}<div class="sm">⚠ {auditCheck.error}</div>{/if}
        {#if auditState}
          <div class="sm">
          {#if !auditState.available}The history can't be checked — {auditState.note}
          {:else if auditState.ok && auditState.legacy}✓ {plural(auditState.checked, "line")} checked, none altered. {plural(auditState.legacy, "older one")} can't be checked.
          {:else if auditState.ok}✓ {plural(auditState.checked, "line")} checked, none altered.
          {:else}⚠ The history was altered — {auditState.note}{/if}
          </div>
          {#each auditState.breaks ?? [] as problem}<div class="sm mono">line {problem.line}: {problem.reason}</div>{/each}
        {:else}
          <div class="sm">no history to check yet</div>
        {/if}
        {#if receiptState}
          <div class="sm">
          {#if receiptState.available === false}The task records can't be checked — {receiptState.note}
          {:else if (receiptState.checked ?? 0) === 0 && !(receiptState.breaks ?? []).length}no task records yet — each finished task adds one
          {:else if receiptState.ok}✓ {plural(receiptState.checked, "task record")} checked, none altered.
          {:else}⚠ a task record was altered or is missing{/if}
          </div>
          {#each receiptState.breaks ?? [] as problem}<div class="sm mono">{problem.receipt}: {problem.reason}</div>{/each}
        {/if}
      </div>
    </details>
    <details class="fold sec">
      <summary class="lab">Limits — what each kind of action may do</summary>
      <div class="sm">Every action goes through one check first. The model only asks; Aura decides.</div>
      {#each safety?.safety_core?.tiers ?? [] as tier}
        <div class="orow"><span class="okey">{TIERS[tier.name]?.[0] ?? tier.name}</span><span class="sm">{TIERS[tier.name]?.[1] ?? tier.about}</span></div>
      {/each}
      {#each safety?.safety_core?.budgets ?? [] as budget}
        <div class="orow">
          <span class="okey">An open chat</span>
          <span class="sm">{fmtNum(budget.tokens_spent)}{budget.token_ceiling == null ? " tokens used, no limit set" : ` of ${fmtNum(budget.token_ceiling)} tokens used`} · an action may take {budget.per_call_timeout ?? "?"} seconds</span>
          {#each Object.entries(budget.tool_counts ?? {}).filter(([name]) => budget.tool_caps?.[name]) as [name, count]}
            <span class="sm">{toolName(name)}: {count} of {budget.tool_caps[name]} allowed</span>
          {/each}
        </div>
      {:else}
        <div class="sm">No chat is working right now.</div>
      {/each}
      <div class="sm">Stopped in the last seven days: {plural(safety?.safety_core?.refusals_this_week ?? 0, "action")}. Each is in the history above, with the reason.</div>
    </details>
    {#if area === "advanced"}
      <details class="fold sec">
        <summary class="lab">Tools — when each group is sent to the model ({toolOptions.length})</summary>
        {@render optionRows(toolOptions)}
        {#if optionFault}<div class="sm" role="alert">{optionFault}</div>{/if}
      </details>
      {#if personaFolder}
        <details class="fold sec">
          <summary class="lab">Persona folder</summary>
          <div class="orow"><span class="sm mono">{personaFolder}</span>
            <span class="sm">Aura changes this folder only when you add or delete a pblock. /persona in the terminal uses the same one.</span></div>
        </details>
      {/if}
    {/if}
    {/if}
    <!-- bring-over: who is on this machine; the import stays the terminal's -->
    {#if shows("import")}
    <div class="sec">
      <ImportAgents found={importCands} post={jpost} />
    </div>
    {/if}
    <!-- chat apps and phone, backed by native gateway/approval state. -->
    {#if shows("connections")}
    <div class="sec">
      <div class="lab">Chat apps and phone</div>
      <div class="sm">Aura sends you its questions and the results of scheduled jobs, from every project.</div>
      {#if !channels.some((ch) => ch.configured && ch.kind !== "outbox")}<div class="sm">No chat app is connected yet.</div>{/if}
      {#each channels.filter((ch) => ch.configured) as ch}
        <div class="orow" data-channel-kind={ch.kind}>
          <div class="ohead">
            <span class="okey">{chanName(ch.kind)}</span>
            {#if ch.configured && ch.kind !== "outbox"}
              <button class="sk" aria-label={`remove channel ${ch.kind}`} disabled={chanBusy}
                      onclick={() => reviewChannelRemoval(ch.kind)}>Remove</button>
            {/if}
          </div>
          <span class="sm">{ch.offline_queue ? "Messages that can't be sent are kept in a file on this computer" :
            !ch.configured ? "Not connected" : ch.off ? "Turned off after too many failed messages. Send a test message to turn it on again"
            : ch.paused ? "Waiting a while: the last messages didn't arrive"
            : ch.failures ? `The last ${ch.failures === 1 ? "message" : `${ch.failures} messages`} didn't arrive` : "Connected"}</span>
          {#if ch.available}
            <button class="sk" aria-label={`Send a test message — test channel ${ch.kind}`} disabled={chanBusy}
                    onclick={() => reviewChannelTest(ch.kind)}>Send a test message</button>
          {/if}
        </div>
      {:else}
        <div class="sm">loading…</div>
      {/each}
      <div class="nk">
        <select bind:value={chanKind} aria-label="channel kind" disabled={chanBusy} onchange={() => { chanRes = null; chanChatId = ""; }}>
          <option value="telegram">Telegram</option>
          <option value="discord">Discord</option>
          <option value="slack">Slack</option>
          <option value="webhook">Another service (webhook)</option>
        </select>
        {#if chanKind !== "telegram" && chanKind !== "outbox"}
          <input class="oin" bind:value={chanUrl} disabled={chanBusy}
                 placeholder="https://…" aria-label="channel webhook url" />
        {/if}
        {#if chanKind === "telegram"}
          <input class="oin" type="password" bind:value={chanSecret} autocomplete="off" disabled={chanBusy}
                 placeholder="the bot's token, shown as dots" aria-label="channel secret" />
        {/if}
        <button class="accb" aria-label="Connect — review channel setup" onclick={reviewChannelSetup} disabled={chanBusy}>
          {chanBusy ? "One moment…" : "Connect"}
        </button>
      </div>
      <div class="sm after">{CHAN_HELP[chanKind]}</div>
      {#if chanRes}
        <div class="orow" role={chanRes.ok === false ? "alert" : "status"} data-channel-result={chanRes.kind}>
          {#if chanRes.ok === false}
            <span class="sm">✗ {chanRes.error || chanRes.detail || "It didn't work. Nothing was changed."}</span>
          {:else if chanRes.operation === "test"}
            <span class="sm">The test message was sent.</span>
          {:else if chanRes.operation === "remove"}
            <span class="sm">The chat app and its saved login were removed.</span>
          {:else}
            <span class="sm">Saved.</span>
          {/if}
        </div>
      {/if}
      {#if chanPending}
        <div class="ecard" use:ask role="alertdialog" aria-label={`channel ${chanPending.operation === "setup" ? "setup" : chanPending.operation === "remove" ? "removal" : chanPending.operation} confirmation`}>
          <div class="etitle">{chanPending.operation === "setup" ? `Connect ${chanName(chanPending.kind)}?`
            : chanPending.operation === "test" ? (chanPending.kind === "outbox" ? "Write a test message to the file?" : `Send a test message to ${chanName(chanPending.kind)}?`)
            : `Remove ${chanName(chanPending.kind)}?`}</div>
          <div class="sm">{chanPending.operation === "setup"
            ? `${chanWho && chanPending.kind === "telegram" ? `Messages go to the chat with ${chanWho}. ` : ""}Its login goes to your saved keys and is never shown here.`
            : chanPending.operation === "test"
              ? (chanPending.kind === "outbox" ? "It stays on this computer." : "A real message goes out now.")
              : "Aura forgets it and its login. Your other chat apps stay."}</div>
          <div class="ebtns">
            <button class="accb" aria-label={`confirm channel ${chanPending.operation === "setup" ? "setup" : chanPending.operation === "remove" ? "removal" : chanPending.operation}`}
                    onclick={confirmChannelAction} disabled={chanBusy}>Yes — continue</button>
            <button class="dis" aria-label="cancel channel action" onclick={() => chanPending = null} disabled={chanBusy}>Cancel</button>
          </div>
        </div>
      {/if}
      <div class="ecard calm" role="region" aria-label="phone approvals">
        <div class="etitle">Answer from your phone, or here</div>
        <div class="sm">Accept or deny here is the same answer as in a terminal. Your phone is not contacted.</div>
        {#each phoneApprovals as approval}
          <div class="orow" data-phone-approval={approval.id}>
            <div class="ohead">
              <span class="okey mono">{approval.tool} · {approval.grade}</span>
              <span class="sm">approval {approval.id}</span>
            </div>
            <span class="sm">{approval.target} — {approval.intent || "approval requested"}</span>
            <span class="sm">expires {new Date(approval.expires_ts * 1000).toLocaleString()}</span>
            <div class="ebtns">
              <button class="accb" aria-label={`review phone approval ${approval.id}`} disabled={phoneBusy}
                      onclick={() => reviewPhoneDecision(approval, "approve")}>Review accept</button>
              <button class="dis" aria-label={`review phone denial ${approval.id}`} disabled={phoneBusy}
                      onclick={() => reviewPhoneDecision(approval, "deny")}>Review deny</button>
            </div>
          </div>
        {:else}
          <div class="sm">nothing is waiting for an answer</div>
        {/each}
        {#if phoneRes}
          <div class="sm" role={phoneRes.ok ? "status" : "alert"}>{phoneRes.ok
            ? `Your answer was saved: ${phoneRes.outcome}.`
            : phoneRes.error || "Your answer was not saved."}</div>
        {/if}
      </div>
      {#if phonePending}
        <div class="ecard" use:ask role="alertdialog" aria-label="phone approval confirmation">
          <div class="etitle">{phonePending.decision === "approve" ? "Accept" : "Deny"} this request?</div>
          <div class="sm">{phonePending.approval.tool} → {phonePending.approval.target}.
            Your answer counts for this one request. Your safety settings don't change.</div>
          <div class="ebtns">
            <button class={phonePending.decision === "approve" ? "accb" : "dis"}
                    aria-label="confirm phone approval" onclick={confirmPhoneDecision} disabled={phoneBusy}>
              Yes — {phonePending.decision === "approve" ? "accept once" : "deny"}
            </button>
            <button class="dis" aria-label="cancel phone approval" onclick={() => phonePending = null} disabled={phoneBusy}>Cancel</button>
          </div>
        </div>
      {/if}
    </div>
    {/if}
  </div>

{:else if view === "insights"}
  <div class="pg">
    {#snippet usageTable(by: "day" | "model" | "task", rows: UsageRow[])}
      <div class="wide"><table class="usage" aria-label={`usage by ${by}`}>
        <thead><tr>
          <th>{by === "day" ? "Day" : by === "model" ? "Model" : "Task"}</th>
          <th>Runs</th><th>Sent</th><th>Of it cached</th><th>Received</th><th>Cost</th>
        </tr></thead>
        <tbody>
          {#each rows as row}
            <tr>
              <th scope="row"><span class="cell" title={row[by]}>{row[by] || `(${by} not recorded)`}</span></th>
              <td>{fmtNum(row.runs)}</td><td>{fmtNum(row.in)}</td>
              <td>{fmtNum(row.cached)}</td><td>{fmtNum(row.out)}</td>
              <td>
                {row.cost == null ? "price not set" : `$${row.cost.toFixed(4)}`}
                {#if row.unknown}
                  <small>{row.unknown} {row.unknown === 1 ? "run" : "runs"} without a price</small>
                {/if}
              </td>
            </tr>
          {:else}
            <tr><td colspan="6">No runs recorded in this view.</td></tr>
          {/each}
        </tbody>
      </table></div>
    {/snippet}
    {#if usageLoaded && !ctxCard}
      <div class="ecard" role="alert" aria-label="insights context error">
        <div class="efix">Context, cache, chat statistics and governor details could not be read. No zero or empty replacement is being shown.</div>
      </div>
    {/if}
    {#if shows("usage")}
    <div class="sec" role="region" aria-label="usage and cost">
      <div class="nk between"><div class="lab">Usage and cost</div>
        <div class="nk">
          <select aria-label="usage period" bind:value={usageSince} onchange={() => void loadUsage()}>
            <option value="today">Today</option><option value="7d">Last 7 days</option>
            <option value="30d">Last 30 days</option><option value="">All time</option>
          </select>
          <select aria-label="usage projects" bind:value={usageScope} onchange={() => void loadUsage()}>
            <option value="project">This project</option><option value="all">All projects</option>
          </select>
        </div></div>
      <div class="sm">In tokens. A cost shows only for models that have a price.</div>
      {#if !usageLoaded}
        <div class="sm">loading usage and cost…</div>
      {:else if usageError}
        <div class="ecard" role="alert"><div class="efix">{usageError}</div></div>
      {:else if !usageByDay.length && !usageByModel.length && !usageByTask.length}
        <div class="sm">{usageSince || usageScope === "all" ? "Nothing was used in this time." : "No usage recorded yet — it starts with your first task."}</div>
      {:else}
        <div class="lab space">Per day</div>
        {@render usageTable("day", usageByDay)}
        <div class="lab space">Per model</div>
        {@render usageTable("model", usageByModel)}
        <div class="lab space">Per task</div>
        {@render usageTable("task", usageByTask)}
      {/if}
    </div>
    {/if}
    {#if shows("usage")}
    <div class="sec" role="region" aria-label="what fills the context">
      <div class="lab">What fills the model's memory right now</div>
      {#if ctxCard?.context?.recorded}
        <div class="sm">{fmtNum(ctxCard.context.used)} / {fmtNum(ctxCard.context.window)} tokens · {ctxCard.context.pct}% · reply reserve {fmtNum(ctxCard.context.reply_reserve)} · free {fmtNum(ctxCard.context.free)}</div>
        {#each ctxCard.context.rows as row}
          <div class="orow" data-context-category={row.category}>
            <span class="okey mono">{row.category}</span>
            <span class="sm">{fmtNum(row.tokens)} tokens · {fmtNum(row.chars)} chars · {row.pct}% of the window{row.note ? ` · ${row.note}` : ""}</span>
          </div>
        {/each}
        <div class="sm">older parts get summarised at {fmtNum(ctxCard.context.fire_tokens)} tokens ({fmtNum(ctxCard.context.fire_pct)}% full).</div>
      {:else}
        <div class="sm">{ctxCard?.context?.note ?? "nothing measured yet — open a chat"}</div>
      {/if}
    </div>
    {/if}
    {#if shows("advanced")}
    <details class="fold sec" data-testid="inside">
      <summary class="lab">Behind the scenes — repeated text, actions and summaries</summary>
      <div role="region" aria-label="cache reuse">
      <div class="lab space">Repeated text</div>
      <div class="sm">Models charge less for text they have already seen, so more is better.</div>
      {#if ctxCard?.cache?.calls != null}
        <div class="sm">{ctxCard.cache.pct}% of what Aura sent was the same as the request before, over {plural(ctxCard.cache.calls, "request")}.</div>
        {#if ctxCard.cache.server_reports}
          <div class="sm">Your model's service says it reused {ctxCard.cache.server_pct}% ({fmtNum(ctxCard.cache.server_cached)} of {fmtNum(ctxCard.cache.server_prompt)} tokens).</div>
        {:else}
          <div class="sm">Your model's service doesn't say how much it reused.</div>
        {/if}
        {#each ctxCard?.cache?.divergence ?? [] as change}
          <div class="orow"><span class="sm">{change.reason}: {plural(change.calls, "time")}, {fmtNum(change.resent_chars)} characters read again</span></div>
        {/each}
      {:else}
        <div class="sm">nothing recorded yet</div>
      {/if}
      </div>
      <div role="region" aria-label="chat statistics">
      <div class="lab space">Actions in this project</div>
      {#if ctxCard?.stats?.total_calls != null}
        <div class="sm">{plural(ctxCard.stats.total_calls, "action")} so far</div>
        {#each ctxCard?.stats?.tools ?? [] as [tool, calls]}
          <div class="orow"><span class="sm"><span class="okey">{toolName(tool)}</span> · {plural(calls, "time")}{ctxCard.stats.refused?.[tool] ? ` · ${ctxCard.stats.refused[tool]} stopped or failed` : ""}</span></div>
        {/each}
        {#if ctxCard?.stats?.top_targets?.length}<div class="sm">Most used: {ctxCard.stats.top_targets.map(([target, n]: [string, number]) => `${target} (${n})`).join(", ")}</div>{/if}
      {:else}
        <div class="sm">nothing recorded yet</div>
      {/if}
      </div>
      <div role="region" aria-label="governor state and history">
      <div class="lab space">Summaries of long chats</div>
      {#if ctxCard?.governor?.recorded}
        <div class="sm">The open chat summarises its older part when it is {fmtNum(ctxCard.governor.fire_pct)}% full.</div>
      {/if}
      {#if ctxCard?.governor?.history_recorded}
        {#each ctxCard.governor.history.compactions as row}
          <div class="orow"><span class="sm">{row.ts ? `${new Date(row.ts * 1000).toLocaleString()} · ` : ""}{plural(row.dropped, "older message")} became a summary, {row.kept} kept as they were</span></div>
        {/each}
        {#each ctxCard.governor.history.prunes as row}
          <div class="orow"><span class="sm">{row.ts ? `${new Date(row.ts * 1000).toLocaleString()} · ` : ""}old results shortened{row.chars == null ? "" : ` by ${fmtNum(row.chars)} characters`}</span></div>
        {/each}
      {:else if ctxCard}
        <div class="sm">none yet</div>
      {/if}
      </div>
    </details>
    {/if}
  </div>

{:else if view === "help"}
  <div class="pg">
    {#if area === "all"}<div class="findrow"><a class="sk" href="#/settings">← Settings</a><span class="lab">Models</span></div>{/if}
    <div class="sec">
      <div class="lab">Models</div>
      {#if chatModel}
        <div class="orow"><div class="ohead mrow"><span class="okey">This chat</span>
          <span class="sm mval">{chatModel.model || "no model chosen yet"}</span>
          <button class="sk" aria-label="change this chat's model" onclick={() => ui.modelPicker = "chat"}>Change</button></div></div>
      {/if}
      <div class="orow"><div class="ohead mrow"><span class="okey">New chats</span>
        <span class="sm mval">{defaultModel || "no model chosen yet"}</span>
        <button class="sk" aria-label="change the model for new chats" onclick={() => ui.modelPicker = "default"}>Change</button></div></div>
    </div>
    <div class="sec">
      <div class="lab">Your models</div>
      {#each warnings as w}
        <div class="ecard" role="alert">
          <div class="etitle">Context warning</div>
          <div class="efix">{w.text}</div>
          <button class="sk fixbtn" aria-label="review context warning" onclick={() => warningReview = w}>Review the fix</button>
        </div>
      {/each}
      {#if warningReview}
        <div class="ecard" use:ask role="alertdialog" aria-label="context warning fix">
          <div class="etitle">Choose a model with a workable context window</div>
          <div class="efix">{warningReview.text}</div>
          <div class="sm">Choose a model below, or add one that can read more at once. Aura can't raise the provider's limit.</div>
          <div class="ebtns">
            <button class="accb" onclick={() => { document.getElementById(modelListId)?.scrollIntoView(); warningReview = null; }}>Review model choices</button>
            <button class="dis" onclick={() => warningReview = null}>Dismiss</button>
          </div>
        </div>
      {/if}
      <div id={modelListId}>
      {#each modelsUsed as m}
{@render modelCard(m)}
      {:else}
        <div class="sm">no models yet — add one below</div>
      {/each}
      {#if modelsUnused.length}
        <details class="fold">
          <summary class="lab">Other apps Aura looks for ({modelsUnused.length}) — no model chosen yet</summary>
          {#each modelsUnused as m}
{@render modelCard(m)}
          {/each}
        </details>
      {/if}
      </div>
      {#if pendingPrice}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm model price">
          <div class="etitle">Set the price for {pendingPrice.name}?</div>
          <div class="efix mono">${pendingPrice.input}/million input tokens · ${pendingPrice.output}/million output tokens</div>
          <div class="sm">Aura uses this price to show what your tasks cost. The provider is not contacted.</div>
          <div class="ebtns">
            <button class="accb" onclick={confirmPrice} disabled={priceBusy}>Yes — set the price</button>
            <button class="dis" onclick={() => pendingPrice = null} disabled={priceBusy}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if priceFault}
        <div class="ecard" role="alert">
          <div class="etitle">The model price was not saved</div>
          <div class="efix">{priceFault}</div>
        </div>
      {/if}
      {#if useRow}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm model use">
          <div class="etitle">{useRow.scope === "chat" ? `Use ${useRow.id} in this chat?` : `Use ${useRow.id} for new chats?`}</div>
          <div class="sm">{useRow.scope === "chat" ? "takes effect from this chat's next turn" : "chats you already have keep their own model"}</div>
          <div class="ebtns">
            <button class="accb" onclick={() => { const r = useRow; useRow = null; if (r) void doUse(r); }}>Yes</button>
            <button class="dis" onclick={() => useRow = null}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if useMsg && !useMsg.ok}
        <div class="ecard" role="alert">
          <div class="etitle">Model selection wasn't changed</div>
          <div class="efix">{useMsg.error || "the model selection was refused"}</div>
          <div class="ebtns"><button class="dis" onclick={() => useMsg = null}>Close</button></div>
        </div>
      {/if}
      {#if makerPreview}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm maker settings">
          <div class="etitle">Use {makerPreview.id}'s maker settings or keep Aura's?</div>
          <div class="sm">The model's maker suggests these values. Keeping Aura's removes any you saved before for this model.</div>
          <div class="efix mono">{JSON.stringify(makerPreview.sampling?.values ?? {})}</div>
          <div class="sm">source: {makerPreview.sampling?.source || "not recorded"}</div>
          <div class="ebtns">
            <button class="accb" onclick={() => void confirmMaker("maker")}>Yes — use maker settings</button>
            <button class="dis" onclick={() => void confirmMaker("aura")}>Keep Aura's settings</button>
            <button class="dis" onclick={() => makerPreview = null}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if makerResult}
        <div class="ecard" role={makerResult.ok ? "status" : "alert"}>
          <div class="etitle">{makerResult.ok ? "Model sampling settings" : "Model sampling wasn't changed"}</div>
          <div class="efix">{makerResult.error || (makerResult.sampling?.choice === "maker"
            ? "Using the maker's settings for this model." : "Keeping Aura's own prompt and sampling choices.")}</div>
          <div class="ebtns"><button class="dis" onclick={() => makerResult = null}>Close</button></div>
        </div>
      {/if}
      {#if helperConfirm}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm helper model">
          <div class="etitle">Use {helperConfirm.id} as the helper model?</div>
          <div class="sm">Aura will use this model for the small jobs it hands off.</div>
          <div class="ebtns">
            <button class="accb" onclick={() => void confirmHelper()}>Yes — use as helper</button>
            <button class="dis" onclick={() => helperConfirm = null}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if helperUseResult}
        <div class="ecard" role={helperUseResult.ok ? "status" : "alert"}>
          <div class="etitle">{helperUseResult.ok ? "Helper model saved" : "Helper model wasn't changed"}</div>
          <div class="efix">{helperUseResult.error || helperUseResult.state || "the shared helper setting was not changed"}</div>
          <div class="ebtns"><button class="dis" onclick={() => helperUseResult = null}>Close</button></div>
        </div>
      {/if}
      {#if helperTestPreview}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm helper test">
          <div class="etitle">Check the helper model?</div>
          <div class="efix mono">{helperTestPreview.helper?.name || helperTestPreview.helper?.model}</div>
          <div class="efix mono">estimate: {helperTestPreview.est?.tokens ?? "?"} tokens{helperTestPreview.est?.cost_usd != null ? ` · $${helperTestPreview.est.cost_usd}` : " · cost not recorded"}</div>
          <div class="sm">Saying yes sends one small request to the model.</div>
          <div class="ebtns">
            <button class="accb" onclick={() => void confirmHelperTest()}>Yes — check helper</button>
            <button class="dis" onclick={() => helperTestPreview = null}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if helperTestResult}
        <div class="ecard" role={helperTestResult.ok ? "status" : "alert"}>
          <div class="etitle">helper check: {helperTestResult.helper?.value === "yes" ? "passed" : "failed"}
            {#if helperTestResult.helper?.of != null} · {helperTestResult.helper?.kept}/{helperTestResult.helper?.of} identifiers{/if}</div>
          <div class="efix">{helperTestResult.error || `${helperTestResult.ms ?? "?"} ms · helper answered`}</div>
          <div class="ebtns"><button class="dis" onclick={() => helperTestResult = null}>Close</button></div>
        </div>
      {/if}
      {#if testPreview}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm model test">
          <div class="etitle">Test {testPreview.id}?</div>
          <div class="efix mono">estimate: {testPreview.est?.tokens ?? "?"} tokens{testPreview.est?.cost_usd != null ? ` · $${testPreview.est.cost_usd}` : " · cost not recorded"}{testPreview.est?.note ? ` · ${testPreview.est.note}` : ""}</div>
          <div class="sm">Saying yes sends one real test request to the model.</div>
          <div class="ebtns">
            <button class="accb" onclick={confirmModelTest}>Yes — test now</button>
            <button class="dis" onclick={() => testPreview = null}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if testOut}
        <div class="ecard" role="status">
          <div class="etitle">Test — {testOut.ping === "ok" ? "it answered" : "it did not answer"}</div>
          <div class="efix mono">est. {testOut.est?.tokens} tokens{testOut.est?.cost_usd != null ? ` · $${testOut.est.cost_usd}` : ""}{testOut.est?.note ? ` · ${testOut.est.note}` : ""}{testOut.ms != null ? ` · ${testOut.ms} ms` : ""}</div>
          {#if testOut.error}<div class="efix">{testOut.error}</div>{/if}
          <div class="ebtns"><button class="dis" onclick={() => testOut = null}>Close</button></div>
        </div>
      {/if}
      {#if promptState}
        <div class="ecard" role="status">
          <div class="etitle">Prompt — {promptState.model}</div>
          <div class="efix">{promptState.origin}</div>
          {#if promptState.note}<div class="sm">{promptState.note}</div>{/if}
          <div class="ebtns">
            <button class="accb" onclick={() => promptResetConfirm = true}>Reset the prompt</button>
            <button class="dis" onclick={() => promptState = null}>Close</button>
          </div>
        </div>
      {/if}
      {#if promptResetConfirm}
        <div class="ecard" use:ask role="alertdialog" aria-label="confirm prompt reset">
          <div class="etitle">Reset the old tuned prompt copy?</div>
          <div class="sm">This removes an old changed copy of Aura's instructions. The standard ones stay the same.</div>
          <div class="ebtns">
            <button class="accb" onclick={() => void resetPrompt()}>Yes — reset the prompt</button>
            <button class="dis" onclick={() => promptResetConfirm = false}>Cancel</button>
          </div>
        </div>
      {/if}
      {#if fbState}
        <div class="ecard" role="status">
          <div class="etitle">Backup models</div>
          <div class="sm">If your model fails, Aura goes on with the first of these that answers. Click them in the order you want.</div>
          <div class="nk" role="group" aria-label="backup models">
            {#each modelsUsed.filter((m) => m.model && (m.id || m.name) !== fbState.active) as m}
              {@const at = fbPick.indexOf(m.id || m.name)}
              <button class="sk" aria-pressed={at >= 0} class:chosen={at >= 0}
                      onclick={() => toggleBackup(m.id || m.name)}>{at >= 0 ? `${at + 1}. ` : ""}{m.model} · {m.name}</button>
            {:else}
              <span class="sm">Add a second model first.</span>
            {/each}
          </div>
          {#if fbFault}<div class="efix" role="alert">{fbFault}</div>{/if}
          <div class="ebtns">
            <button class="accb" onclick={() => void saveFallback()}>Save</button>
            <button class="dis" onclick={() => fbState = null}>Close</button>
          </div>
        </div>
      {/if}
      {#if fitState}
        <div class="ecard" role="status">
          <div class="etitle">Will it fit — this computer</div>
          <div class="efix">{fitState.says}</div>
          {#if fitState.models?.length}
            {#each fitState.models as fm}
              <div class="efix">{fm.name}: {fm.fit} — {fm.why}</div>
            {/each}
          {:else}
            <div class="efix">{fitState.note || "not recorded — no installed models found"}</div>
          {/if}
          <div class="ebtns"><button class="dis" onclick={() => fitState = null}>Close</button></div>
        </div>
      {/if}
      <div class="nk">
        <button class="sk" onclick={showFallback}>Backup models</button>
        <button class="sk" onclick={showLocalFit}>What fits this computer</button>
        <button class="sk" onclick={showPromptClick}>Prompt</button>
      </div>
    </div>
    <div class="sec">
      <div class="lab">Add a model</div>
      <div class="nk">
        <select aria-label="where the model is" value={addWhere}
                onchange={(e) => { addWhere = e.currentTarget.value; addForm = {}; addFound = null; addMsg = null; }}>
          <option value="">On this computer, or another address</option>
          {#each setupHelp as help}<option value={help.name}>{help.label}</option>{/each}
        </select>
      </div>
      {#if addHelp}
        <div class="sm" role="group" aria-label={`setup help ${addHelp.name}`}>
          {addHelp.label} {addHelp.note} Make a key at
          <a href={`https://${addHelp.key_page}`} target="_blank" rel="noreferrer">{addHelp.key_page}</a>, then paste it here.</div>
      {/if}
      <div class="nk">
        {#if !addHelp}
          <input class="oin mono" bind:value={addForm.base_url} oninput={() => addFound = null}
                 placeholder="localhost:11434" aria-label="endpoint base url" />
        {/if}
        <input class="oin mono" type="password" bind:value={addForm.key} oninput={() => addFound = null} autocomplete="off"
               placeholder={addHelp ? "API key" : "API key, if it needs one"} aria-label="API key" />
        <button class={addFound ? "sk" : "accb"} data-testid="find-models" disabled={addBusy} onclick={() => void findModels()}>
          {addBusy && !addFound ? "Looking…" : "Find its models"}</button>
      </div>
      {#if addFound}
        <div class="nk">
          <input class="oin" list={`${modelListId}-found`} bind:value={addForm.model} aria-label="model name"
                 placeholder={`Pick one of ${addFound.length} — type to search`} />
          <datalist id={`${modelListId}-found`}>{#each addFound as name}<option value={name}></option>{/each}</datalist>
          <button class="accb" aria-label="add model" disabled={addBusy || !(addForm.model ?? "").trim()}
                  onclick={() => void addModel()}>Add</button>
        </div>
      {/if}
      {#if addMsg?.ok}
        <div class="efix" role="status">Added {addMsg.model}{addMsg.default ? " — new chats use it" : ". New chats keep their model until you change it above"}.{addMsg.key_stored ? " The key is in the keystore." : ""}</div>
      {:else if addMsg}
        <div class="efix" role="alert">{addMsg.error || "nothing was added"}</div>
      {/if}
    </div>
  </div>

{:else if view === "dev"}
  <!-- the developer page: read-only, no secrets, palette-reached -->
  <div class="pg">
    <div class="sec">
      <div class="lab">Engine</div>
      <div class="orow"><span class="okey">Version</span><span class="sm">{dev?.version ?? "…"}</span></div>
      <div class="orow"><span class="okey">Running for</span><span class="sm">{dev?.uptime_s != null ? fmtUp(dev.uptime_s) : "…"}</span></div>
      <div class="orow"><span class="okey">Addresses the page can ask</span><span class="sm">{dev?.route_count ?? "…"}</span></div>
    </div>
    <div class="sec">
      <div class="lab">Replay tests — record a task, then run it again</div>
      <div class="sm">Recording uses the configured model on a copy of this project. Replays use only the saved replies.</div>
      <div class="nk">
        <input class="oin" aria-label="regression name" bind:value={regressName} placeholder="recording name" />
      </div>
      <textarea class="oin devtext" aria-label="regression task" bind:value={regressTask} placeholder="task to record"></textarea>
      <div class="ebtns">
        <button class="sk" aria-label="record regression" disabled={devBusy} onclick={reviewRegressRecord}>Record</button>
      </div>
      {#if devRegress === null}<div class="sm" role="alert">The recordings could not be read.</div>{/if}
      {#each devRegress?.recordings ?? [] as recording}
        <div class="ohead" data-testid="regression-recording">
          <span class="okey mono">{recording.name}</span>
          <button class="sk" aria-label={"run regression " + recording.name} disabled={devBusy}
            onclick={() => reviewRegressRun(recording.name)}>Run replay</button>
        </div>
      {:else}
        {#if devRegress}<div class="sm">no recordings yet</div>{/if}
      {/each}
      {#if devOutcome?.kind === "record" && devOutcome.recorded}
        <div class="efix" role="status">recording saved: {devOutcome.name} · {devOutcome.replies} saved replies · {devOutcome.run?.steps} steps</div>
        {#if devOutcome.run?.error}<div class="keyfault" role="alert">recording error: {devOutcome.run.error}</div>{/if}
      {/if}
      {#if devOutcome?.kind === "regress-run"}
        {#each devOutcome.results ?? [] as result}
          <div class="orow" data-testid="regression-result">
            <span class="okey">{result.same ? "SAME" : "CHANGED"} · {result.name}</span>
            {#each result.diffs ?? [] as diff}<span class="sm">{diff}</span>{/each}
            {#if result.where}<span class="sm">{result.where}</span>{/if}
          </div>
        {/each}
      {/if}
    </div>
    <div class="sec">
      <div class="lab">Training records</div>
      <div class="sm">Saves this project's task records for training. Anything that looks like a secret is removed first.</div>
      <button class="sk" aria-label="export training records" disabled={devBusy} onclick={reviewTrainingExport}>Export training records</button>
      {#if devOutcome?.kind === "training-export" && devOutcome.ok}
        <div class="efix" role="status">{devOutcome.name} · {devOutcome.stats?.records} records · {devOutcome.stats?.message_turns} message turns · {devOutcome.stats?.tool_calls} tool calls · scrubbed</div>
      {/if}
    </div>
    <div class="sec">
      <div class="lab">Old tests — pick, check, run and compare</div>
      <div class="sm">Checking needs no model. Running sends requests to your model and saves the result.</div>
      {#if devEval === null}<div class="sm" role="alert">The tests and results could not be read.</div>{/if}
      {#each devEval?.tasks ?? [] as task}
        <label class="ohead devcheck">
          <input type="checkbox" aria-label={"eval task " + task.id} value={task.id} bind:group={evalSelected} />
          <span class="okey mono">{task.id}</span><span class="sm">{task.category} · {task.prompt}</span>
        </label>
      {/each}
      <div class="ebtns">
        <button class="sk" aria-label="check eval" disabled={devBusy} onclick={checkEval}>Check selected</button>
        <button class="sk" aria-label="run eval" disabled={devBusy} onclick={reviewEvalRun}>Run selected</button>
      </div>
      <div class="devcompare">
        <select aria-label="eval before result" bind:value={evalBefore}>
          <option value="">before…</option>
          {#each devEval?.results ?? [] as result}<option value={result.name}>{result.name} · {result.passed}/{result.total}</option>{/each}
        </select>
        <select aria-label="eval after result" bind:value={evalAfter}>
          <option value="">after…</option>
          {#each devEval?.results ?? [] as result}<option value={result.name}>{result.name} · {result.passed}/{result.total}</option>{/each}
        </select>
        <button class="sk" aria-label="compare eval" disabled={devBusy} onclick={compareEval}>Compare</button>
      </div>
      {#if devOutcome?.kind === "eval-check" && devOutcome.summary}
        <div class="efix" role="status">{devOutcome.summary}</div>
        {#each devOutcome.rows ?? [] as row}<div class="sm">{row.ok ? "ok" : "BAD"} · {row.id}{row.why ? ` · ${row.why}` : ""}</div>{/each}
      {/if}
      {#if devOutcome?.kind === "eval-run" && devOutcome.result}
        {@const evalDoc = devOutcome.result}
        <div class="efix" role="status">test score {evalDoc.passed}/{evalDoc.tasks?.length ?? 0} · {evalDoc.tokens} tokens</div>
        {#each evalDoc.tasks ?? [] as row}<div class="sm">{row.passed ? "PASS" : "FAIL"} · {row.id}{row.why ? ` · ${row.why}` : ""}</div>{/each}
      {/if}
      {#if devOutcome?.kind === "eval-compare"}
        {#each devOutcome.lines ?? [] as line}<div class="sm devline">{line}</div>{/each}
      {/if}
    </div>
    {#if devPending}
      <div class="ecard" use:ask role="alertdialog" aria-label={devPending.kind === "record" ? "confirm regression recording" : devPending.kind === "regress-run" ? "confirm regression replay" : devPending.kind === "eval-run" ? "confirm eval run" : "confirm training export"}>
        <div class="etitle">{devPending.kind === "record" ? "Record this run?" : devPending.kind === "regress-run" ? "Replay this recording?" : devPending.kind === "eval-run" ? "Run these tests with your model?" : "Export the training records?"}</div>
        {#if devPending.kind === "eval-run"}
          <div class="efix">Selected: {devPending.tasks.join(", ")}. This uses model calls and saves the results; the full set is not picked by itself.</div>
        {:else if devPending.kind === "training-export"}
          <div class="efix">Writes trajectories.jsonl with anything that looks like a secret removed. No training starts.</div>
        {:else}
          <div class="efix">{devPending.name}{devPending.kind === "record" ? " uses model calls on a project copy." : " uses only its saved replies."}</div>
        {/if}
        <div class="ebtns">
          <button class="accb" disabled={devBusy} onclick={confirmDeveloperAction}>Yes — continue</button>
          <button class="dis" disabled={devBusy} onclick={() => devPending = null}>Cancel</button>
        </div>
      </div>
    {/if}
    {#if devBusy}<div class="sm" role="status">{devStep || "Working…"}</div>{/if}
    {#if devFault}<div class="keyfault" role="alert">{devFault}</div>{/if}
    <div class="sec">
      <div class="lab">Latest events — type and time only</div>
      {#each dev?.events ?? [] as e}
        <div class="orow" data-testid="dev-event">
          <span class="okey mono">#{e.id} {e.kind}</span>
          <span class="sm">{new Date(e.ts * 1000).toLocaleTimeString()}{e.chat ? ` · ${e.chat}` : ""}</span>
        </div>
      {:else}
        <div class="sm">no events yet — they appear as chats work</div>
      {/each}
    </div>
  </div>
{/if}

<style>
.pg { padding: 20px 24px; display: grid; gap: 14px; align-content: start; overflow: auto; max-width: 1040px; }
.sec { border: 1px solid var(--line); border-radius: var(--r-big); padding: 16px 18px; background: var(--raised); box-shadow: var(--shadow); }
.lab { color: var(--text); font: 600 14px/1.3 var(--display); letter-spacing: -.005em; margin-bottom: 10px; }
.lab.space { margin-top: 8px; }
.orow { display: grid; gap: 3px; padding: 12px 0; border-bottom: 1px solid var(--line); }
.setrow button { justify-self: start; padding: 4px 12px; }
.fold > summary { cursor: pointer; list-style: none; display: flex; align-items: center; gap: 8px; }
.fold > summary::-webkit-details-marker { display: none; }
.fold > summary::before { content: "›"; color: var(--muted); transition: transform var(--t-fast) var(--ease); }
.fold[open] > summary::before { transform: rotate(90deg); }
/* A plain on/off setting: name and meaning on the left, a real switch on the right. */
.orow:has(> .ohead > .tgl) { grid-template-columns: 1fr auto; column-gap: 24px; align-items: center; }
.orow:has(> .ohead > .tgl) > .ohead { display: contents; }
.orow:has(> .ohead > .tgl) > .ohead > .okey { grid-column: 1; grid-row: 1; }
.orow:has(> .ohead > .tgl) > .ohead > .tgl { grid-column: 2; grid-row: 1 / span 2; }
.orow:has(> .ohead > .tgl) > .oabout { grid-column: 1; grid-row: 2; }
.ohead > .tgl { position: relative; width: 36px; height: 20px; padding: 0; border-radius: 999px;
  font-size: 0; color: transparent; border: 1px solid var(--line-2); background: var(--raised-2);
  transition: background var(--t-fast) var(--ease), border-color var(--t-fast) var(--ease); }
.ohead > .tgl::before { content: ""; position: absolute; top: 2px; left: 2px; width: 14px; height: 14px;
  border-radius: 50%; background: var(--muted); transition: transform var(--t-fast) var(--spring), background var(--t-fast) var(--ease); }
.ohead > .tgl[aria-pressed="true"] { background: var(--acc); border-color: var(--acc); }
.ohead > .tgl[aria-pressed="true"]::before { transform: translateX(16px); background: var(--on-acc); }
.ohead > .tgl:focus-visible { outline: 2px solid var(--acc); outline-offset: 2px; }
.orow:last-child { border-bottom: none; }
.ohead { display: flex; gap: 8px; align-items: center; }
.okey { color: var(--text); font-size: 13.5px; font-weight: 500; }
.oabout { color: var(--muted); font-size: 12.5px; }
.uo { color: var(--warn); font-size: 10.5px; border: 1px solid var(--warn);
  border-radius: 999px; padding: 0 6px; }
.chg { color: var(--ok); }
select, .tgl, .oin { background: var(--raised-2); color: var(--text-2);
  border: 1px solid var(--line-2); border-radius: var(--r-ctl); font: inherit; font-size: 13px;
  padding: 5px 10px; max-width: 320px; transition: border-color var(--t-fast) var(--ease); }
select:hover, .tgl:hover, .oin:hover { border-color: color-mix(in oklch, var(--acc) 35%, var(--line-2)); }
.tgl[aria-pressed="true"] { color: var(--acc); border-color: color-mix(in oklch, var(--acc) 45%, transparent);
  background: color-mix(in oklch, var(--acc) 10%, transparent); }
.oin { color: var(--text); }
.nk { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.nk .oin { flex: 1; }
.inlink { color: var(--text); text-decoration: underline; }
.levels { display: grid; gap: 6px; margin-top: 8px; }
.level { display: flex; gap: 10px; align-items: baseline; padding: 10px 12px; cursor: pointer;
  border: 1px solid var(--line-2); border-radius: var(--r-ctl); }
.level:hover { border-color: color-mix(in oklch, var(--acc) 35%, var(--line-2)); }
.level.on { border-color: var(--acc); background: color-mix(in oklch, var(--acc) 8%, transparent); }
.level > span { display: grid; gap: 2px; }
.level.on .sm { color: var(--text); }
.level input { accent-color: var(--acc); }
.keyfault { color: var(--err); font-size: 12px; margin-top: 6px; }
.accb { background: var(--acc); color: var(--on-acc); border: none; font-weight: 600;
  border-radius: var(--r-ctl); padding: 6px 14px; cursor: pointer; font: inherit; font-size: 13px; }
.accb:hover:not(:disabled) { filter: brightness(1.08); }
.sm { color: var(--muted); font-size: 12.5px; }
.sk { background: none; border: 1px solid var(--line-2); border-radius: var(--r-ctl);
  color: var(--text-2); cursor: pointer; font: inherit; font-size: 12px; padding: 3px 10px; }
.mono { font-family: var(--mono, monospace); }
.pg > *, .sec > * { min-width: 0; }
.pg { grid-template-columns: minmax(0, 1fr); }
.sec { overflow-wrap: anywhere; }
details.sec > summary { margin-bottom: 0; }
details.sec[open] > summary { margin-bottom: 10px; }
.health { grid-template-columns: minmax(0, 1fr) auto; column-gap: 16px; align-items: center; }
.health > .sm { grid-column: 1; }
.health > .fixbtn { grid-column: 2; grid-row: 1 / span 2; }
.pre { white-space: pre-wrap; max-height: 360px; overflow: auto; margin: 10px 0; }
.mark { width: 16px; color: var(--warn); font-weight: 600; text-align: center; }
.mark.good { color: var(--ok); }
.hist { display: grid; grid-template-columns: 104px minmax(0, 1fr) auto; gap: 12px; padding: 5px 0; font-size: 13px; }
.hist .when { color: var(--muted); }
@media (max-width: 820px) { .hist { grid-template-columns: minmax(0, 1fr); gap: 2px; } }
.hist.bad > span:nth-child(2) { color: var(--text); font-weight: 500; }
.after { margin: 4px 0 18px; }
.ecard.calm { border-color: var(--line-2); }
.findrow.top { margin-bottom: 14px; }
.between { justify-content: space-between; align-items: center; margin-top: 0; }
.between .nk { margin-top: 0; }
.fold > summary { cursor: pointer; }
.fold > summary .sm { margin-left: 8px; font-weight: 400; }
.tick { display: inline-flex; gap: 6px; align-items: center; font-size: 13px; color: var(--text-2); }
.wide { overflow-x: auto; }
.usage { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
.usage :is(th, td) { padding: 7px 0 7px 18px; text-align: right; font-weight: 400; color: var(--text-2);
  border-bottom: 1px solid var(--line); vertical-align: top; white-space: nowrap; }
.usage :is(th, td):first-child { padding-left: 0; text-align: left; color: var(--text); width: 40%; }
.usage thead th { color: var(--muted); font-size: 12px; }
.usage small { display: block; color: var(--muted); font-size: 12px; }
.usage .cell { display: block; max-width: 340px; overflow: hidden; text-overflow: ellipsis; }
.plain { border-collapse: collapse; font-size: 12.5px; color: var(--text-2); }
.plain :is(th, td) { padding: 4px 22px 4px 0; text-align: left; font-weight: 400; }
.plain th { color: var(--text); }
.findrow { display: flex; gap: 6px; align-items: center; margin-bottom: 6px; }
.findrow .oin { flex: 1; }
.ecard { border: 1px solid var(--accent); border-radius: 8px; padding: 10px 12px;
  background: var(--raised); display: grid; gap: 6px; }
.etitle { font-weight: 600; }
.efix { font-size: 12px; color: var(--text-2); }
.ebtns { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 2px; }
.sec > .ebtns { margin-top: 12px; }
.sec > .ebtns + .sm { margin-top: 8px; }
.dis { background: none; border: 1px solid var(--line-strong); border-radius: 4px;
  color: var(--text-2); cursor: pointer; font: inherit; font-size: 12px; }
.devtext { display: block; width: min(100%, 620px); max-width: 620px; min-height: 64px;
  margin-top: 6px; resize: vertical; }
.devcheck { align-items: baseline; }
.devcompare { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; margin-top: 6px; }
.devline { white-space: pre-wrap; }
.fixbtn { margin-top: 2px; justify-self: start; cursor: pointer; }
.badges { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 2px; }
.bdg { font-size: 10.5px; border: 1px solid var(--line-strong); border-radius: 999px;
  padding: 0 8px; color: var(--text-2); }
.bdg.on { border-color: var(--ok); color: var(--ok); }
.mrow .okey { min-width: 90px; }
.mval { flex: 1; min-width: 0; overflow-wrap: anywhere; color: var(--text-2); }
.sk.chosen { border-color: var(--ok); color: var(--text); }
</style>
