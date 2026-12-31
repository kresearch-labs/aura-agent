<!-- Discovery.svelte — command & option discovery (design target 12,
workflow 3). Everything comes from the live registries: /api/v1/commands and
/api/v1/options. No hardcoded counts. Running a command reuses the existing
generic chat command endpoint, so /persona gets its real question flow in
chat, and every option deep-links into settings search. -->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { onMount } from "svelte";
import { ui } from "../lib/state.svelte";
import { nav } from "../lib/router";
import { applyCommandResult, runChatCommand, type CommandLine } from "../lib/commands";

type Cmd = { name: string; desc: string; usage: string; group: string;
             example: string; aliases: string[] };
type Opt = { key: string; section: string; label: string; about: string;
             kind: string; value: string; changed: boolean };

let tab = $state<"commands" | "options">("commands");
let q = $state("");
let commands = $state<Cmd[]>([]);
let options = $state<Opt[]>([]);
let openCmd = $state<string | null>(null);
let busyCmd = $state("");
let fault = $state("");
let commandResult = $state<{ name: string; lines: CommandLine[] } | null>(null);

async function jget(u: string): Promise<any> {
  try {
    const r = await fetchApi(u, { headers: { "X-Aura-App": "1" } });
    return r.ok ? r.json() : null;
  } catch { return null; }
}

onMount(async () => {
  const [c, o] = await Promise.all([jget("/api/v1/commands"), jget("/api/v1/options")]);
  commands = c?.commands ?? [];
  options = o?.options ?? [];
});

const groups = $derived.by(() => {
  const ql = q.trim().toLowerCase();
  const hit = groupsOf(commands.filter((c) =>
    !ql || `${c.name} ${c.desc} ${c.usage} ${(c.aliases || []).join(" ")} `.toLowerCase().includes(ql)));
  return hit;
});
function groupsOf(rows: Cmd[]): [string, Cmd[]][] {
  const m = new Map<string, Cmd[]>();
  for (const c of rows) {
    const g = c.group || "", arr = m.get(g) ?? [];
    arr.push(c); m.set(g, arr);
  }
  return [...m.entries()].sort(([a], [b]) => a.localeCompare(b));
}
const shownOpts = $derived.by(() => {
  const ql = q.trim().toLowerCase();
  return options.filter((o) => !ql ||
    `${o.key} ${o.label} ${o.about} ${o.section}`.toLowerCase().includes(ql));
});
const optSections = $derived.by(() => groupsOfSections(shownOpts));
function groupsOfSections(rows: Opt[]): [string, Opt[]][] {
  const m = new Map<string, Opt[]>();
  for (const o of rows) {
    const arr = m.get(o.section) ?? [];
    arr.push(o); m.set(o.section, arr);
  }
  return [...m.entries()].sort(([a], [b]) => a.localeCompare(b));
}

async function runInChat(c: Cmd) {
  if (!ui.currentChatId || busyCmd) return;
  busyCmd = c.name; fault = ""; commandResult = null;
  try {
    const result = await runChatCommand(c.name);
    if (result.error) {
      fault = result.status === 0
        ? "couldn't reach Aura — check that the engine is running, then try again"
        : result.error;
      return;
    }
    commandResult = { name: c.name, lines: result.lines };
    const note = await applyCommandResult(result);
    if (note) commandResult = { name: c.name, lines: [...result.lines, { text: note, spans: [] }] };
    // Informational results stay visible here. Tasks/actions open their real
    // destination through applyCommandResult; nothing is posted a second time.
  } finally { busyCmd = ""; }
}
function openInSettings(o: Opt) {
  ui.settingsQuery = o.key;
  nav("settings");
}
</script>

<div class="measure">
  <header>
    <h1>Commands &amp; options</h1>
    <p class="muted">Everything Aura can do by name. Commands run in the current chat; options edit in Settings.</p>
  </header>

  <div class="tabs">
    <button class:active={tab === "commands"} onclick={() => tab = "commands"}
            aria-pressed={tab === "commands"}>Commands</button>
    <button class:active={tab === "options"} onclick={() => tab = "options"}
            aria-pressed={tab === "options"}>Options</button>
    <span class="counts mono">{commands.length} slash commands · {options.length} options</span>
  </div>

  <input class="q" bind:value={q} placeholder="filter by word — name, description, key"
         aria-label="filter commands and options" />

  {#if !ui.currentChatId && tab === "commands"}
    <div class="info">Open a chat to run a command — /persona also answers as a question flow there.</div>
  {/if}
  {#if fault}<div class="err" role="alert">{fault}</div>{/if}
  {#if commandResult}
    <div class="cmdresult" role="region" aria-label="command result">
      <div class="mono sm">{commandResult.name}</div>
      {#each commandResult.lines as line}
        <div class="mono resultline">{line.text}</div>
      {/each}
    </div>
  {/if}

  {#if tab === "commands"}
    {#if !commands.length}<div class="muted">loading…</div>{/if}
    {#each groups as [g, rows] (g)}
      <section>
        <h2>{g || "commands"}</h2>
        {#each rows as c (c.name)}
          <div class="row">
            <button class="cmdname mono" onclick={() => openCmd = openCmd === c.name ? null : c.name}
                    aria-expanded={openCmd === c.name}>{c.name}</button>
            <span class="desc">{c.desc}</span>
            <button class="mini" onclick={() => runInChat(c)}
                    disabled={!ui.currentChatId || busyCmd !== ""}
                    title={`post ${c.name} into this chat ${c.name === "/persona" ? "(its picker opens as a question)" : ""}`}>
              {busyCmd === c.name ? "…" : "run"}
            </button>
          </div>
          {#if openCmd === c.name}
            <div class="detail">
              <div class="mono">usage: {c.usage || c.name}</div>
              {#if c.aliases?.length}<div class="sm muted">also: {c.aliases.join(", ")}</div>{/if}
              {#if c.example}<div class="sm mono">for example: {c.example}</div>{/if}
            </div>
          {/if}
        {/each}
      </section>
    {:else}
      <div class="muted">no commands match.</div>
    {/each}
  {:else}
    {#each optSections as [s, rows] (s)}
      <section>
        <h2>{s}</h2>
        {#each rows as o (o.key)}
          <div class="row opt">
            <span class="key mono">{o.key}</span>
            <span class="desc">{o.label}
              {#if o.changed}<span class="changed" title="changed from its default">· changed</span>{/if}
              <span class="sm muted"> {o.about}</span>
            </span>
            <span class="val mono">{o.value}</span>
            <button class="mini" onclick={() => openInSettings(o)} title="open this option in Settings">edit</button>
          </div>
        {/each}
      </section>
    {:else}
      <div class="muted">loading…</div>
    {/each}
  {/if}
</div>

<style>
.measure { max-width: 860px; margin: 0 auto; padding: 24px 20px 64px; color: var(--text); }
h1 { font-size: 20px; margin: 0 0 4px; }
h2 { font-size: 13px; margin: 18px 0 4px; color: var(--text-2); }
p { margin: 0; }
.muted { color: var(--muted); }
.sm { font-size: 12px; }
.mono { font-family: var(--mono, monospace); }
.err { color: var(--err); font-size: 12.5px; margin: 6px 0; }
.cmdresult { background: var(--raised); border-left: 2px solid var(--accent);
             padding: 6px 10px; margin: 8px 0; max-height: 240px; overflow: auto; }
.resultline { color: var(--text-2); font-size: 12.5px; white-space: pre-wrap; margin-top: 3px; }
.info { color: var(--text-2); background: var(--raised); border-left: 2px solid var(--accent);
        padding: 6px 10px; font-size: 12.5px; margin: 8px 0; }
.tabs { display: flex; gap: 12px; align-items: baseline; margin: 12px 0 10px; }
.tabs button { background: none; border: none; font: inherit; cursor: pointer;
               color: var(--muted); padding: 2px 0; border-bottom: 2px solid transparent; }
.tabs button.active { color: var(--text); border-bottom-color: var(--accent); }
.counts { margin-left: auto; color: var(--muted); font-size: 12px; }
.q { width: 100%; box-sizing: border-box; background: var(--bg); color: var(--text);
     border: 1px solid var(--line); border-radius: 4px; padding: 6px 9px; font: inherit; font-size: 13px; }
input:focus-visible, button:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.row { display: flex; align-items: baseline; gap: 10px; padding: 4px 0;
       border-bottom: 1px solid var(--line); }
.row:hover { background: var(--raised); }
.cmdname { background: none; border: none; cursor: pointer; color: var(--accent);
           font-size: 12.5px; padding: 0; white-space: nowrap; text-align: left; min-width: 110px; }
.desc { flex: 1; font-size: 12.5px; color: var(--text-2); min-width: 120px; }
.detail { margin-left: 20px; padding: 4px 0 6px; font-size: 12.5px; color: var(--text-2); }
.key { font-size: 12px; white-space: nowrap; }
.val { font-size: 11.5px; color: var(--muted); white-space: nowrap; }
.changed { color: var(--accent); font-size: 11px; margin-left: 6px; }
.mini { background: none; border: 1px solid var(--line); border-radius: 4px;
        color: var(--text-2); cursor: pointer; padding: 1px 8px; font-size: 11px; }
.mini:hover { border-color: var(--line-strong); color: var(--text); }
button:disabled { opacity: 0.45; cursor: default; }
</style>
