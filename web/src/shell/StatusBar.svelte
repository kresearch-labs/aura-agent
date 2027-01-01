<!-- StatusBar.svelte — the 28 px bottom strip. Numbers move off ctx_state + llm_usage events;
     engine dot off the SSE stream itself (the stream dying IS the engine signal).
-->

<script lang="ts">
import { comboWords } from "../lib/keys";
import { ui } from "../lib/state.svelte";
import { fetchApi } from "../lib/api";
import { displaySettingValue } from "../panel/switchData";
import { onMount } from "svelte";
import { askWords } from "../lib/words";

let switchSettings = $state<Record<string, unknown>>({});
let settingsChat = "";
let settingsGeneration = 0;

async function loadSwitchSettings() {
  const cid = ui.currentChatId;
  const generation = ++settingsGeneration;
  if (settingsChat !== cid) {
    settingsChat = cid;
    switchSettings = {};
    ui.chatSettings = {};
    ui.statusModel = "";
  }
  if (!cid) return;
  try {
    const r = await fetchApi(`/api/v1/chats/${encodeURIComponent(cid)}/settings`, {
      headers: { "X-Aura-App": "1" },
    });
    if (!r.ok) return;
    const next = await r.json();
    if (generation !== settingsGeneration || cid !== ui.currentChatId) return;
    switchSettings = next;
    ui.chatSettings = next;
    if (typeof next.model === "string") ui.statusModel = next.model;
    if (next.context?.total > 0) ui.statusContextPct = next.context.used / next.context.total;
  } catch { /* keep the last good view until reconnect/reload */ }
}

$effect(() => {
  void ui.currentChatId;
  void ui.panelGen;
  void ui.modelGen;
  void loadSwitchSettings();
});

function switchWord(key: string): string {
  return displaySettingValue(key, switchSettings[key]);
}

// live values ride ui: statusModel/sandboxRequired/options-fed cost — no props
// (the single mount passed none, which made model "—" and sandbox a lie).
let ctx = $derived(ui.statusContextPct);
let tok = $derived(ui.statusTok);
let clock = $state("");
const tick = setInterval(() => {
  const n = new Date();
  clock = `${String(n.getHours()).padStart(2, "0")}:${String(n.getMinutes()).padStart(2, "0")}`;
}, 30_000);
onMount(() => {
  const n = new Date();
  clock = `${String(n.getHours()).padStart(2, "0")}:${String(n.getMinutes()).padStart(2, "0")}`;
  return () => clearInterval(tick);
});

function statusWord(kind: string) {
  return kind === "up" ? (ui.currentChatId && ui.activity.working ? (ui.activity.stopping ? "stopping…" : "working…") : "ready") : kind === "reconnecting" ? "reconnecting…" : "stopped";
}
function statusGlyph(kind: string) { return kind === "up" ? "●" : "◌"; }
function sandboxWord(required: boolean) { return required ? "sandbox on" : "sandbox auto"; }
// The everyday switches: only the ones moved off their default are counted here;
// all of them stay one click away in the right panel's More.
const SWITCHES: [string, string, string][] = [
  ["research", "research", "normal"], ["thinking", "think", "auto"], ["proof", "proof", "off"],
  ["web", "web", "auto"], ["findaway", "find a way", "on"], ["helper", "subagents", "auto"],
  ["budget", "budget", "none"],
];
const allSwitches = $derived(SWITCHES.map(([key, label, dflt]) => {
  const value = switchWord(key) || dflt;
  return { label, value, changed: value !== dflt };
}));
const changedSwitches = $derived(allSwitches.filter((s) => s.changed));
function openSwitches() {
  ui.rightPanelOpen = true;
  queueMicrotask(() => document.querySelector<HTMLDetailsElement>("details[data-panel-more]")?.setAttribute("open", ""));
}
</script>

<footer class="status">
  <img class="item slogo" src="./aura-logo-64.png" alt="" aria-hidden="true" />
  <span class="item mono">{ui.statusModel || "—"}</span>
  <button class="item mono ctx" onclick={() => (window.location.hash = "#/insights")}
          title="How much of the chat the model can hold is used — open the details"
          data-accent={ctx >= 0.8 ? "amber" : ""}>
    context {ctx > 0 ? `${Math.max(1, Math.round(ctx * 100))}%` : "—"}
  </button>
  {#if tok}<span class="item mono">{tok >= 1000 ? `${(tok / 1000).toFixed(1)}k tokens` : `${tok} tokens`}</span>{/if}
  {#if ui.statusCost > 0}<span class="item mono">${ui.statusCost.toFixed(4)}</span>{/if}
  <span class="item mono" title="Sandbox: closes commands off from the rest of the computer. On: only there. Auto: used when this computer has one. Not available: this computer has none yet">{switchWord("sandbox") ? `sandbox ${switchWord("sandbox")}` : sandboxWord(ui.sandboxRequired)}</span>
  <span class="item mono switch-setting">{askWords(String(switchSettings.mode || "act"), String(switchSettings.assist || "L2"))}</span>
  {#if changedSwitches.length}
  <button class="item swsum" onclick={openSwitches}
          title={allSwitches.map((s) => `${s.label} ${s.value}`).join(" · ")}
          aria-label={`${changedSwitches.length} switch${changedSwitches.length === 1 ? "" : "es"} changed: ${allSwitches.map((s) => `${s.label} ${s.value}`).join(", ")}`}>
    {`${changedSwitches.length} switch${changedSwitches.length === 1 ? "" : "es"} changed`}
  </button>
  {/if}
  <span class="item mono engine" data-state={ui.engine} role="status"
        aria-live="off">{statusGlyph(ui.engine)} {statusWord(ui.engine)}</span>
  {#if ui.offline}<span class="item mono off" title="web research will say so">offline — web research says so</span>{/if}
  <span class="item mono clock">{clock}</span>
  <span class="item mono">{comboWords("Ctrl+K")} search</span>
</footer>

<style>
.status { padding: 0 14px 0 20px;
  display: flex; align-items: center; gap: 14px; height: 100%; overflow: hidden;
  white-space: nowrap; font-size: 12px;
  grid-column: 1 / -1; }
.item { color: var(--muted); }
.mono { font-family: var(--font); font-size: 12px; }
.slogo { width: 14px; height: 14px; object-fit: contain; }
.ctx { background: none; border: none; cursor: pointer; color: var(--muted); }
.ctx[data-accent="amber"] { color: var(--warn); }
.ctx:hover { color: var(--text); }
.engine[data-state="up"] { color: var(--ok); }
.engine[data-state="reconnecting"] { color: var(--warn); }
.engine[data-state="stopped"] { color: var(--err); }
.off { color: var(--warn); }
.swsum { background: none; border: none; cursor: pointer; font: inherit; font-size: 12px;
  padding: 2px 8px; border-radius: var(--r-pill); }
.swsum:hover, .swsum:focus-visible { color: var(--text); background: var(--hover); }
.mark-text { color: var(--mark); }
.clock { margin-left: auto; }
</style>
