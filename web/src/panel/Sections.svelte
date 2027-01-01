<!-- Data: generation-gated fetches (gen bumps on bus events the parent feeds down) + a 5 s
     processes poll while mounted.
-->

<script lang="ts">
// A command's program by name only: "C:\\…\\venv\\Scripts\\python.exe -m pytest" → "python -m pytest".
function shortCommand(command: string): string {
  return command.replace(/(?<=^|\s)(?:[A-Za-z]:)?(?:[\\/][^\s"'\\/]+)+[\\/]([^\s"'\\/]+?)(?:\.exe)?(?=\s|$)/gi, "$1");
}
import { fetchApi } from "../lib/api";
import { checkBad, checkDetail, checkWords, programFailed, programWords, runWords } from "../lib/words";
import { onMount } from "svelte";
import { ui, persist } from "../lib/state.svelte";
import { nav } from "../lib/router";
import { teamAgainMs, teamLine, teamState } from "../lib/team";

let {
  chatId = "",
  gen = 0,                       // bumped by the parent on bus activity
  activity = { step: 0, phase: "", used: 0, working: false },
  checks = { receipt: "", proof: null, missing: [] as string[] },
  switches = undefined,
}: {
  chatId?: string;
  gen?: number;
  switches?: import("svelte").Snippet;
  activity?: { step: number; phase: string; used?: number; working: boolean;
               budgetUsed?: number; budgetCeiling?: number };
  checks?: { receipt?: string; proof?: unknown; missing?: string[];
             rows?: { kind: string; status: string; detail?: string; command?: string }[] };
} = $props();

type PlanItem = { id: string; text: string; status: string; note?: string; phase?: number };
let plan = $state<{ done: number; total: number; items: PlanItem[]; title?: string; progress?: string; file?: string;
  saved?: boolean; state?: string; phase?: number; phases?: string[] }>({ done: 0, total: 0, items: [] });
let planSaid = $state("");
async function planDo(line: string) {
  planSaid = "";
  const r = await fetchApi(`/api/v1/chats/${chatId}/command`, {
    method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
    body: JSON.stringify({ line }) }).catch(() => null);
  if (!r?.ok) { planSaid = "That didn't work. Try again."; return; }
  await refresh();
  if (line === "/plan save") planSaid = `Saved in your project: ${plan.file?.split(/[\\/]/).pop() ?? "PLAN.md"}`;
}
let showAllPlan = $state(false);
// A plan with phases shows the phase it is in; Ctrl+T shows all of it
const shownPlan = $derived(showAllPlan ? plan.items : plan.items.filter((item) =>
  (plan.phases?.length ?? 0) > 1 ? item.phase === plan.phase : item.status !== "done"));
let helpers = $state<{ id: string; name: string; task: string; status: string; started: number;
  finished?: number; finished_ts?: number; steps?: number; summary?: string }[]>([]);
let helperFinished = $state<Record<string, number>>({});
let helperNow = $state(Date.now());
const shownHelpers = $derived(helpers.filter((helper) =>
  helper.status === "running" || helperNow - (helperFinished[helper.id] ?? helperNow) < 60_000));
const foldedHelpers = $derived(helpers.length - shownHelpers.length);
let helperDrafts = $state<Record<string, string>>({});
let helperResults = $state<Record<string, { ok: boolean; text: string }>>({});
let helperPending = $state<Record<string, boolean>>({});
let procs = $state<{ id: string; name: string; cmd: string; pid: number; port: number | null; running: boolean; waiting: boolean;
  chat?: string; exit_code?: number | null; stopped?: boolean }[]>([]);
let procResults = $state<Record<string, { ok: boolean; text: string }>>({});
let changed = $state<{ path: string; ts: number; add?: number; del?: number; new?: boolean; gone?: boolean; open?: boolean }[]>([]);
let openFault = $state("");
let envLine = $state("");
let chainState = $state("");
let chainReceipt: string | undefined;
let team = $state<any>({});
let persona = $state<{ enabled: boolean; blocks: { name: string; purpose: string; personal: boolean; in_chat: boolean; on: boolean }[] } | null>(null);
let memory = $state<{ text: string }[]>([]);
let refreshGeneration = 0;
let renderedChat: string | undefined;

function openPersona() {
  ui.workTab = ""; ui.rail = "persona"; persist(); nav("persona");
}
function openProjects() {
  ui.workTab = ""; ui.rail = "projects"; persist(); nav("projects");
}

async function jget(url: string): Promise<any> {
  try {
    const r = await fetchApi(url, { headers: { "X-Aura-App": "1" } });
    return r.ok ? await r.json() : null;
  } catch { return null; }
}

async function openChanged(path: string) {
  const cid = chatId;
  let fault = "";
  try {
    const r = await fetchApi(`/api/v1/chats/${cid}/open-file`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    const d = await r.json().catch(() => null);
    if (!r.ok || !d?.ok) fault = d?.error || "that didn't work";
  } catch { fault = "Aura isn't answering"; }
  if (cid === chatId) openFault = fault ? `Couldn't open ${path}: ${fault}` : "";
}

async function refresh() {
  const generation = ++refreshGeneration;
  const cid = chatId;
  const todoP = cid ? jget(`/api/v1/chats/${cid}/todo`) : Promise.resolve(null);
  const chgP = cid ? jget(`/api/v1/chats/${cid}/changed`) : Promise.resolve(null);
  const [td, ch, ag, en, tm, ps, mm] = await Promise.all([
    todoP, chgP, jget("/api/v1/agents"), jget("/api/v1/environment"), jget("/api/v1/team/status"),
    jget("/api/v1/persona" + (cid ? `?chat=${encodeURIComponent(cid)}` : "")),
    jget("/api/v1/memory"),
  ]);
  if (generation !== refreshGeneration || cid !== chatId) return;
  plan = td ?? { done: 0, total: 0, items: [] };
  changed = ch?.files ?? [];
  persona = ps?.blocks ? ps : null;
  if (ag) applyHelpers(ag.list ?? []);
  if (en) envLine = en.line ?? "";
  if (mm) memory = mm.entries ?? [];
  if (tm) {
    team = tm.team ?? {};
  }
  const receipt = checks.receipt;
  if (receipt && receipt !== chainReceipt) {
    chainReceipt = receipt;
    try {
      const verified = await fetchApi("/api/v1/report/verify", {
        method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const result = verified.ok ? await verified.json() : null;
      if (generation === refreshGeneration && cid === chatId && chainReceipt === receipt && result) {
        chainState = result.ok ? "The record wasn't changed"
          : `The record was changed · ${(result.breaks ?? []).length} problem(s)`;
      }
    } catch {
      if (generation === refreshGeneration && cid === chatId) chainState = "The record could not be checked";
    }
  }
  await refreshProcs();
}

// The team's server has no bus presence either: look again by itself, but only
// for someone who has a team.
$effect(() => {
  if (teamState(team) === "none") return;
  const again = setTimeout(async () => {
    const d = await jget("/api/v1/team/status");
    team = d?.team ?? { ...team };
  }, teamAgainMs(team));
  return () => clearTimeout(again);
});

async function refreshProcs() {
  const pr = await jget("/api/v1/processes");
  if (pr) procs = (pr.list ?? []).filter((p: { chat?: string }) => !p.chat || p.chat === chatId);   // this chat's own
}

async function refreshHelpers() {
  const agents = await jget("/api/v1/agents");
  if (agents) applyHelpers(agents.list ?? []);
}

function applyHelpers(rows: typeof helpers) {
  const now = Date.now();
  const next = { ...helperFinished };
  for (const helper of rows) {
    if (helper.status === "running") delete next[helper.id];
    else next[helper.id] ??= Math.round(1000 * (helper.finished ?? helper.finished_ts ?? now / 1000));
  }
  helperFinished = next;
  helperNow = now;
  helpers = rows;
}

async function helperAction(id: string, action: "steer" | "stop") {
  const text = helperDrafts[id] ?? "";
  if (helperPending[id] || (action === "steer" && !text.trim())) return;
  const sourceChat = chatId;
  helperPending = { ...helperPending, [id]: true };
  helperResults = { ...helperResults, [id]: { ok: true, text: action === "steer" ? "sending guidance…" : "requesting stop…" } };
  try {
    const r = await fetchApi(`/api/v1/agents/${id}/${action}`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify(action === "steer" ? { text } : {}),
    });
    const d = await r.json().catch(() => ({}));
    const accepted = r.ok && d?.ok === true;
    const result = accepted
      ? String(d.note || (action === "steer" ? "guidance queued" : "stop requested"))
      : String(d?.error || `request failed (${r.status})`);
    if (sourceChat !== chatId) return;
    helperResults = { ...helperResults, [id]: { ok: accepted, text: result } };
    if (accepted && action === "steer") helperDrafts = { ...helperDrafts, [id]: "" };
    if (accepted) await refreshHelpers();
  } catch (error) {
    if (sourceChat === chatId) {
      helperResults = { ...helperResults, [id]: { ok: false, text: String(error) } };
    }
  } finally {
    helperPending = { ...helperPending, [id]: false };
  }
}

$effect(() => {
  void gen;
  const cid = chatId;
  if (renderedChat !== cid) {
    renderedChat = cid;
    plan = { done: 0, total: 0, items: [] };
    changed = [];
    persona = null;
  }
  void refresh();
});

onMount(() => {
  const iv = setInterval(refreshProcs, 5000);   // processes have no bus presence
  const helperAge = setInterval(() => { helperNow = Date.now(); }, 1000);
  const planKeys = (event: KeyboardEvent) => {
    if (!event.ctrlKey || event.metaKey || event.altKey || event.shiftKey || event.key.toLowerCase() !== "t") return;
    event.preventDefault();
    showAllPlan = !showAllPlan;
  };
  window.addEventListener("keydown", planKeys);
  return () => {
    clearInterval(iv);
    clearInterval(helperAge);
    window.removeEventListener("keydown", planKeys);
  };
});

function openProcess(id: string) {
  ui.workTab = "process";
  window.dispatchEvent(new CustomEvent("aura:select-process", {
    detail: { chatId, processId: id },
  }));
}

async function stopProc(id: string) {
  const sourceChat = chatId;
  procResults = { ...procResults, [id]: { ok: true, text: "requesting stop…" } };
  try {
    const r = await fetchApi(`/api/v1/processes/${id}/stop`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const d = await r.json().catch(() => ({}));
    const accepted = r.ok && d?.ok === true;
    if (sourceChat !== chatId) return;
    procResults = { ...procResults, [id]: {
      ok: accepted,
      text: accepted ? String(d.note || "stop requested") : String(d?.error || `request failed (${r.status})`),
    } };
    if (accepted) await refreshProcs();
  } catch (error) {
    if (sourceChat === chatId) procResults = { ...procResults, [id]: { ok: false, text: String(error) } };
  }
}

function ago(ts: number): string {
  if (!ts) return "";
  return `${Math.max(1, Math.round(Date.now() / 1000 - ts))}s`;
}
function tokens(n: number): string { return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`; }
function budgetLine(): string {
  const used = activity.budgetUsed ?? 0;
  return activity.budgetCeiling ? `budget ${tokens(used)}/${tokens(activity.budgetCeiling)}`
    : used ? `budget ${tokens(used)}` : "";
}
// Running helpers and programs come out of the fold while they work
// (a helper stays a minute after it finishes).
const working = $derived(shownHelpers.length > 0 || procs.some((p) => p.running));
// "All checks passed" never stands next to a check that didn't.
function endWords(receipt: string): string {
  const words = runWords(receipt);
  return allCheckRows().some((row) => checkBad(String(row.status)))
    ? words.replace(" All checks passed.", " Look at the line above.") : words;
}
function allCheckRows() {
  if (!checks.rows && !checks.receipt && !checks.proof) return [];
  const live = checks.rows ?? (chatId === ui.currentChatId
    ? (ui.lastRunEnd as { checks?: { kind: string; status: string; detail?: string; command?: string }[] } | null)?.checks
    : undefined);
  // only the checks that ran; one that didn't run says nothing about the work
  return ["tests", "claim", "reviewer", "referee", "intent"].flatMap((kind) => {
    const row = live?.find((item) => item.kind === kind);
    return row && !/not reported/.test(String(row.status)) ? [row] : [];
  });
}
</script>

{#snippet helpersAndProcesses()}
<div class="sec">
  <div class="lab">Helpers</div>
  {#if shownHelpers.length}
    {#each shownHelpers as hd (hd.id)}
      <div class="helper" data-agent-id={hd.id}>
        <div class="row">{hd.name} · {ago(hd.started)} · {hd.status}</div>
        <div class="row sm muted">{hd.task}</div>
        {#if hd.steps != null || hd.summary}
          <div class="row sm">{#if hd.steps != null}{hd.steps} steps{/if}{#if hd.steps != null && hd.summary} · {/if}{hd.summary || ""}</div>
        {/if}
        <div class="helper-controls">
          <input class="guidance" bind:value={helperDrafts[hd.id]}
                 aria-label={`guidance for ${hd.name}`} placeholder="guide this helper…"
                 disabled={helperPending[hd.id] || hd.status !== "running"}
                 onkeydown={(e) => { if (e.key === "Enter") void helperAction(hd.id, "steer"); }} />
          <button class="mini" disabled={helperPending[hd.id] || hd.status !== "running" || !(helperDrafts[hd.id] ?? "").trim()}
                  onclick={() => helperAction(hd.id, "steer")}>steer</button>
          <button class="mini" disabled={helperPending[hd.id] || hd.status !== "running"}
                  onclick={() => helperAction(hd.id, "stop")}>stop</button>
        </div>
        {#if helperResults[hd.id]}
          <div class="row sm" class:operation-error={!helperResults[hd.id].ok}
               role={helperResults[hd.id].ok ? "status" : "alert"}>{helperResults[hd.id].text}</div>
        {/if}
      </div>
    {/each}
  {:else if helpers.length}
    <div class="row muted">no active helpers</div>
  {:else}
    <div class="row muted">none running</div>
  {/if}
  {#if foldedHelpers > 0}
    <div class="row sm muted">{foldedHelpers} finished helper{foldedHelpers === 1 ? "" : "s"} folded</div>
  {/if}
</div>

<div class="sec">
  <div class="lab">Processes</div>
  {#if procs.length}
    {#each procs as pr (pr.id)}
      <div class="process" data-process-id={pr.id}>
        <div class="row">
          <button class="link mono" title="open the Process tab"
                  onclick={() => openProcess(pr.id)}>{pr.name || pr.cmd}</button>
          {#if pr.port} · port {pr.port}{/if} · <span class:operation-error={programFailed(pr)}>{programWords(pr)}</span>
          {#if pr.running}
            <button class="mini" onclick={() => stopProc(pr.id)}>stop</button>
          {/if}
        </div>
        {#if procResults[pr.id]}
          <div class="row sm" class:operation-error={!procResults[pr.id].ok}
               role={procResults[pr.id].ok ? "status" : "alert"}>{procResults[pr.id].text}</div>
        {/if}
      </div>
    {/each}
  {:else}
    <div class="row muted">none</div>
  {/if}
</div>
{/snippet}

{#if plan.total > 0}
<div class="sec">
  <div class="lab">Plan</div>
  {#if plan.total > 0}
    {#if plan.title}<div class="row pt">{plan.title}</div>{/if}
    <div class="row">{plan.state === "draft" ? "not started yet" : plan.title ? plan.progress : `plan ${plan.done}/${plan.total} done`} · {showAllPlan ? "all steps" : "open steps · Ctrl+T for all"}</div>
    {#each shownPlan as it, k (it.id)}
      {#if plan.phases?.[it.phase ?? 0] && (k === 0 || shownPlan[k - 1].phase !== it.phase)}
        <div class="row sm ph">{plan.phases[it.phase ?? 0]}</div>
      {/if}
      <div class="row sm" title={it.note || undefined}>
        <span class="mk">{it.status === "done" ? "✓" : it.status === "in_progress" ? "◐" : "○"}</span>
        {it.text}{#if it.note === "not checked"} <span class="muted">not checked</span>{/if}
      </div>
    {:else}
      <div class="row sm muted">all steps done · Ctrl+T to show them</div>
    {/each}
    {#if plan.file}
      <div class="row pbtns">
        <button class="lk" title={plan.file} onclick={() => planDo("/plan open")}>Open the file</button>
        {#if !plan.saved}<button class="lk" onclick={() => planDo("/plan save")}>Save in my project</button>{/if}
      </div>
    {/if}
    {#if planSaid}<div class="row sm muted" role="status">{planSaid}</div>{/if}
  {:else}
    <div class="row muted">no plan open</div>
  {/if}
</div>
{/if}

<div class="sec">
  <div class="lab">Changed</div>
  {#if changed.length}
    {#each changed as cf}
      <div class="row sm chg">
        <span class="path mono" title={cf.path}>{cf.path}</span>
        {#if cf.gone}
          <span class="counts gone">deleted</span>
        {:else if cf.add != null || cf.del != null}
          <span class="counts mono" title="lines added and removed in this chat">+{cf.add ?? 0} −{cf.del ?? 0}</span>
        {/if}
        {#if cf.new}<span class="counts">new</span>{/if}
        <button class="rev" onclick={() => { ui.changesFile = cf.path; ui.workTab = "diff"; }}>See changes</button>
        {#if cf.open}
          <button class="openf" aria-label={`open ${cf.path}`} title="Open it in its own program"
                  onclick={() => openChanged(cf.path)}>Open</button>
        {/if}
      </div>
    {/each}
    {#if openFault}<div class="row sm" role="alert">{openFault}</div>{/if}
  {:else}
    <div class="row muted">nothing yet</div>
  {/if}
  <div class="row sm">
    <button class="rev" onclick={() => { ui.workTab = "checkpoints"; }}>Saved copies</button>
  </div>
</div>

{#if activity.working}
<div class="sec">
  <div class="lab">Activity</div>
  <div class="row">
    {#if activity.working}
      step {activity.step || "—"}{budgetLine() ? ` · ${budgetLine()}` : ""}{activity.phase ? ` · ${activity.phase}` : ""} · working…
    {:else}
      idle
    {/if}
  </div>
</div>
{/if}

{#if working}
{@render helpersAndProcesses()}
{/if}

{#if checks.receipt || checks.proof || allCheckRows().length}
<div class="sec">
  <div class="lab">Checks</div>
  {#if checks.receipt || checks.proof || allCheckRows().length}
    {#each allCheckRows() as row (row.kind)}
      <button class="row sm link check-evidence" aria-label={`${row.kind} evidence`}
              class:good={/pass|match|ran|intact|ok/.test(String(row.status))}
              class:bad={checkBad(String(row.status))}
              onclick={() => { ui.workTab = "report"; }} title="open the Report tab">
        <span class="dot" aria-hidden="true"></span>{checkWords(row.kind, String(row.status))}{row.command ? ` · ${shortCommand(String(row.command))}` : ""}<span class="evid"> · see it</span>
      </button>
      {#if row.detail && row.detail !== checks.missing?.join(", ")}<div class="row sm muted wrap">{checkDetail(row.detail)}</div>{/if}
    {/each}
    <!-- the receipt/proof rows open the Report tab (findings, chain) -->
    <button class="row sm link receipt-line" onclick={() => { ui.workTab = "report"; }}
            title={checks.receipt || "open the Report tab"}>{checks.receipt ? endWords(checks.receipt) : "See the report"}</button>
    {#if checks.proof}
      <button class="row sm link" onclick={() => { ui.workTab = "report"; }}
              title="open the Report tab">
        {#if typeof checks.proof === "string"}
          proof: {checks.proof} · open the report
        {:else}
          proof held · open the report
        {/if}
      </button>
    {/if}
    {#if checks.missing?.length}
      <div class="row sm">missing: {checks.missing.join(", ")}</div>
    {/if}
    {#if chainState}
      <button class="row sm link" onclick={() => { ui.workTab = "report"; }}
              title="open the Report tab">{chainState}</button>
    {/if}
  {:else}
    <div class="row muted">after the next turn</div>
  {/if}
</div>
{/if}

{#if ui.notices.length}
<details class="more">
  <summary>Notices ({Math.min(ui.notices.length, 5)})</summary>
  <div class="sec">
    {#each ui.notices.slice(-5) as n (n.id)}
      <div class="row sm" data-level={n.level}>{n.text}</div>
    {/each}
  </div>
</details>
{/if}

<!-- Less used: folded away so the panel shows what matters now. -->
<details class="more" data-panel-more>
  <summary>More</summary>
  {#if switches}{@render switches()}{/if}
{#if !working}
<details class="folds">
  <summary>Helpers &amp; processes</summary>
{@render helpersAndProcesses()}
</details>
{/if}
<details class="folds">
  <summary>Environment &amp; team</summary>
<div class="sec">
  <div class="lab">Environment</div>
  <div class="row sm">{envLine || "—"}</div>
</div>

<div class="sec">
  <div class="lab">Team</div>
  <div class="row">{teamLine(team)}</div>
</div>
</details>
<div class="sec">
  <div class="lab">Persona</div>
  {#if persona?.blocks}
    <div class="row">{persona.enabled ? "On" : "Off"}</div>
    <div class="row sm muted">{persona.blocks.filter((b) => b.personal || (b.on && persona?.enabled)).map((b) => b.personal ? "Personal" : b.name).join(" · ")}</div>
  {:else}
    <div class="row muted">—</div>
  {/if}
  <div class="row sm">
    <button class="link" onclick={openPersona} title="Every pblock and what it learned">Open Persona</button>
  </div>
</div>
<div class="sec">
  <div class="lab">Memory</div>
  {#if memory.length}
    {#each memory.slice(0, 3) as m}
      <div class="row sm">{m.text}</div>
    {/each}
    {#if memory.length > 3}<div class="row sm muted">{memory.length - 3} more — projects</div>{/if}
  {:else}
    <div class="row muted">nothing learned here yet</div>
  {/if}
  <div class="row sm">
    <button class="link" onclick={openProjects} title="project memory and notebook">open memory ↗</button>
  </div>
</div>
</details>

<style>
.pt { font-weight: 600; color: var(--text); }
.ph { color: var(--text); margin-top: 4px; }
.pbtns { display: flex; gap: 12px; }
.lk { padding: 2px 0; font: inherit; font-size: 12.5px; color: var(--accent); background: none; border: 0; cursor: pointer; }
.lk:hover { text-decoration: underline; }
.sec { padding: 12px 14px; display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; }
.sec + .sec { border-top: 1px solid var(--line); }
.folds { border-top: 1px solid var(--line); }
.folds .sec { border-top: 0; padding-top: 4px; }
.folds summary { cursor: pointer; color: var(--text-2); font-size: 12.5px; padding: 10px 14px; }
.folds summary:hover, .folds summary:focus-visible { color: var(--text); }
.more { border-top: 1px solid var(--line); }
.more > summary { cursor: pointer; list-style: none; display: flex; align-items: center; gap: 6px;
  padding: 12px 14px; color: var(--text-2); font: 600 13px/1.3 var(--display); }
.more > summary::-webkit-details-marker { display: none; }
.more > summary::before { content: "›"; display: inline-block; transition: transform var(--t-fast) var(--ease); }
.more[open] > summary::before { transform: rotate(90deg); }
.more > summary:hover, .more > summary:focus-visible { color: var(--text); }
.lab { color: var(--text); font: 600 13px/1.3 var(--display); margin-bottom: 4px; }
.row { font-size: 13px; color: var(--text-2); display: flex; gap: 6px; align-items: baseline; }
.row.sm { font-size: 12.5px; }
.mk { color: var(--ok); }
.mono { font-family: var(--mono, monospace); }
.rev { margin-left: auto; background: none; border: none; color: var(--acc); cursor: pointer; font-size: 12px; }
.link { background: none; border: none; cursor: pointer; font: inherit; color: var(--text-2);
  text-align: left; padding: 0; border-radius: 4px; }
.link:hover, .link:focus-visible { color: var(--acc); }
.check-evidence { padding: 3px 0; }
.receipt-line { color: var(--muted); font-size: 12px; margin-top: 4px; }
.check-evidence { display: flex; align-items: center; gap: 7px; }
.check-evidence .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--line-2); flex: none; }
.check-evidence.good .dot { background: var(--ok); }
.check-evidence.bad .dot { background: var(--err); }
.check-evidence .evid { color: var(--muted); opacity: 0; transition: opacity var(--t-fast) var(--ease); }
.check-evidence:hover .evid, .check-evidence:focus-visible .evid { opacity: 1; }
.chg { flex-wrap: wrap; row-gap: 0; padding-bottom: 4px; }
.chg .path { flex: 1 0 100%; }
.rev, .openf { white-space: nowrap; }
.openf { background: none; border: none; color: var(--acc); cursor: pointer; font-size: 12px; font-weight: 600; }
.counts { color: var(--ok); font-size: 11px; white-space: nowrap; }
.wrap { overflow-wrap: anywhere; }
.counts.gone { color: var(--err); }
.path { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.muted { color: var(--muted); }
.helper { display: grid; gap: 3px; margin-bottom: 6px; }
.helper-controls { display: flex; align-items: center; gap: 4px; }
.guidance { min-width: 0; flex: 1; background: var(--bg); border: 1px solid var(--line);
  border-radius: 4px; color: var(--text); padding: 2px 5px; font: inherit; font-size: 11.5px; }
.operation-error { color: var(--err); }
.mini { background: none; border: 1px solid var(--line-strong); border-radius: 4px;
  color: var(--text-2); cursor: pointer; padding: 0 6px; font-size: 11px; }
</style>
