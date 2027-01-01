<!-- Switches.svelte — B.10.1: four rows with every value + meaning, six
●/○ toggles two per row; a click opens the small box (meaning, example, this
chat / make permanent); folded: features and presets. -->

<script lang="ts">
import { fetchApi } from "../lib/api";
import { ui, persist } from "../lib/state.svelte";
import { SWITCH_ROWS, TOGGLE_ROWS, FEATURE_SWITCHES, PRESETS, settingsBody, displaySettingValue }
  from "./switchData";

let {
  settings = {} as Record<string, unknown>,
  onApplied = () => {},
}: {
  settings?: Record<string, unknown>;
  onApplied?: () => void;
} = $props();

void persist;   // layout persistence stays centralised in state.svelte

let openKey = $state<string | null>(null);
let folded = $state(true);
// Optimistic values belong only to the chat whose endpoint accepted the
// request. The origin check also protects the render before effects run.
let applied = $state<Record<string, unknown>>({});
let appliedChat = $state(ui.currentChatId);
let applyGeneration = 0;
let settingsError = $state("");
$effect(() => {
  const cid = ui.currentChatId;
  if (appliedChat === cid) return;
  applyGeneration++;
  applied = {};
  appliedChat = cid;
  openKey = null;
  settingsError = "";
});
// Individually switchable features: the snapshot's `features` list is the
// authoritative active set for this chat (suggestions are a separate lane).
function visible(key: string): unknown {
  return (appliedChat === ui.currentChatId && key in applied) ? applied[key]
    : key === "think" ? settings.think || settings.thinking : settings[key];
}
function featureOn(name: string): boolean {
  const features = visible("features");
  return Array.isArray(features) && (features as string[]).includes(name);
}
async function toggleFeature(name: string) {
  const features = visible("features");
  const cur = Array.isArray(features) ? features as string[] : [];
  const next = cur.includes(name) ? cur.filter((n) => n !== name) : [...cur, name].sort();
  await apply("features", next, false);
}

function eff(key: string): string | undefined {
  const v = visible(key);
  return typeof v === "string" ? v : undefined;
}

function current(row: { key: string }): string {
  const v = eff(row.key);
  return typeof v === "string" ? v : (row.key === "mode" ? "act" : "");
}

function toggleValue(row: { key: string }): string {
  // "auto" would promise a sandbox this computer doesn't have
  if (row.key === "sandbox" && settings.sandbox_here === false && visible("sandbox") !== "on") return "not available";
  return displaySettingValue(row.key, visible(row.key));
}

function isOn(row: { key: string; onValue: string }): boolean {
  return toggleValue(row) === row.onValue;
}

// One click moves to the next choice; a row with "auto" can always get back to it
function nextValue(row: { key: string; onValue: string; offValue: string; options: { value: string }[] }): string {
  const values = row.options.map((o) => o.value);
  if (!values.includes("auto")) return isOn(row) ? row.offValue : row.onValue;
  return values[(Math.max(0, values.indexOf(toggleValue(row))) + 1) % values.length];
}

function toggleQuickOptions(key: string) {
  openKey = openKey === key ? null : key;
}

async function apply(key: string, value: string | string[], permanent: boolean) {
  const cid = ui.currentChatId;
  if (!cid) return;
  const generation = ++applyGeneration;
  openKey = null;
  appliedChat = cid;
  applied = { ...applied, [key]: value };
  settingsError = "";
  try {
    const r = await fetchApi(`/api/v1/chats/${encodeURIComponent(cid)}/settings`, {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify(settingsBody(key, value, permanent)),
    });
    const data = await r.json().catch(() => ({}));
    if (generation !== applyGeneration || cid !== ui.currentChatId) return;
    if (!r.ok || data?.ok === false) {
      // Keep the attempted value visible as a draft, but never call it applied.
      settingsError = String(data?.error || `setting was rejected (${r.status})`);
      return;
    }
    ui.panelGen++;              // the status/panel mirrors stir on the same beat
    onApplied();
  } catch (error) {
    if (generation === applyGeneration && cid === ui.currentChatId) settingsError = String(error);
  }
}
</script>

<div class="switches">
  {#if !ui.currentChatId}
    <div class="settings-unavailable" role="status">No current chat — select or create one before changing chat settings.</div>
  {/if}
  {#if settingsError}
    <div class="settings-error" role="alert">{settingsError}</div>
  {/if}
  {#each SWITCH_ROWS as row}
    <button class="row" disabled={!ui.currentChatId} onclick={() => openKey = openKey === row.key ? null : row.key}
            aria-expanded={openKey === row.key}>
      <span class="lab">{row.label}</span>
      <span class="val mono">{row.options.find((o) => o.value === current(row))?.name ?? (current(row) || "—")}</span>
    </button>
    {#if openKey === row.key}
      <div class="pop" role="dialog" aria-label={`${row.label} options`}>
        {#each row.options as o}
          <button class="opt" class:cur={current(row) === o.value} disabled={!ui.currentChatId}
                  onclick={() => apply(row.key, o.value, false)}>
            <span class="ov mono">{o.name ?? o.value}</span>
            <span class="om">{o.meaning}</span>
          </button>
        {/each}
        <div class="ex mono">{row.example}</div>
        <div class="perm">
          <button class="pb" disabled={!ui.currentChatId} onclick={() => apply(row.key, current(row), true)}>make permanent</button>
          <span class="pn">new chats start with it</span>
        </div>
      </div>
    {/if}
  {/each}

  <div class="toggles" role="group" aria-label="quick switches">
    {#each TOGGLE_ROWS as t}
      <div class="quick-choice">
        <button class="tg" class:on={isOn(t)} aria-pressed={isOn(t)} disabled={!ui.currentChatId}
                title={`${t.label} — ${toggleValue(t) || ""}`}
                onclick={() => apply(t.key, nextValue(t), false)}>
          {isOn(t) ? "●" : toggleValue(t) === "auto" ? "◐" : "○"} {t.label} <span class="quick-val mono">{toggleValue(t)}</span>
        </button>
        <button class="more" aria-label={`${t.label} options`} title={`${t.label}: this chat or make permanent`}
                aria-expanded={openKey === t.key} disabled={!ui.currentChatId}
                onclick={() => toggleQuickOptions(t.key)}>⋯</button>
      </div>
      {#if openKey === t.key}
        <div class="pop quick-pop" role="dialog" aria-label={`${t.label} options`}>
          {#each t.options as o}
            <button class="opt" class:cur={toggleValue(t) === o.value} disabled={!ui.currentChatId}
                    onclick={() => apply(t.key, o.value, false)}>
              <span class="ov mono">{o.value}</span><span class="om">{o.meaning}</span>
            </button>
          {/each}
          {#if t.key === "sandbox" && settings.sandbox_here === false}
            <div class="om ex">This computer has no sandbox yet. You can get one in Settings, under Safety.</div>
          {/if}
          <div class="ex mono">{t.example}</div>
          <div class="perm">
            <button class="pb" disabled={!ui.currentChatId || toggleValue(t) === "not available"} onclick={() => apply(t.key, toggleValue(t), true)}>make permanent</button>
            <span class="pn">new chats start with it</span>
          </div>
        </div>
      {/if}
    {/each}
  </div>

  <button class="fold" onclick={() => folded = !folded} aria-expanded={!folded}>
    {folded ? "▸" : "▾"} features and presets
  </button>
  {#if !folded}
    <div class="feat">
      <div class="ftoggles">
        {#each FEATURE_SWITCHES as f}
          <button class="tg" class:on={featureOn(f)} aria-pressed={featureOn(f)} disabled={!ui.currentChatId}
                  title={`toggle ${f} for this chat's session`}
                  onclick={() => toggleFeature(f)}>
            {featureOn(f) ? "●" : "○"} {f}
          </button>
        {/each}
      </div>
      <div class="pres">
        {#each PRESETS as p}
          <button class="pb" disabled={!ui.currentChatId} onclick={() => apply("preset", p, false)}>{p}</button>
        {/each}
      </div>
    </div>
  {/if}
</div>

<style>
.switches { display: grid; gap: 2px; }
.settings-unavailable { color: var(--muted); font-size: 12px; padding: 4px 6px; }
.settings-error { color: var(--err); font-size: 12px; padding: 4px 6px; }
.switches button:disabled { cursor: not-allowed; opacity: .55; }
.row { display: flex; justify-content: space-between; align-items: center;
  background: none; border: none; padding: 4px 6px; cursor: pointer;
  color: var(--text-2); font: inherit; border-radius: var(--r-ctl); padding: 6px 8px; }
.row:hover, .row:focus-visible { background: var(--hover); }
.lab { color: var(--muted); font-size: 12.5px; }
.val { color: var(--text); font-size: 12.5px; }
.pop { border: 1px solid var(--line-2); border-radius: var(--r-card); background: var(--raised); box-shadow: var(--pop);
  padding: 6px; margin: 2px 0 4px; display: grid; gap: 2px; }
.opt { display: grid; grid-template-columns: auto 1fr; gap: 8px; text-align: left;
  background: none; border: none; padding: 4px 6px; cursor: pointer; border-radius: 4px;
  color: var(--text-2); font: inherit; }
.opt:hover, .opt:focus-visible { background: var(--hover); }
.opt.cur { background: var(--press); color: var(--text); }
.ov { color: var(--acc); }
/* The app-level .ov utility is a fixed modal overlay; option values are text. */
.switches .ov { position: static; inset: auto; background: transparent; }
.om { font-size: 12.5px; }
.ex { color: var(--muted); font-size: 11.5px; padding: 4px 6px 0; }
.perm { display: flex; gap: 8px; align-items: center; padding: 4px 6px 2px; }
.pb { background: var(--acc); color: var(--on-acc); border: none; border-radius: var(--r-ctl);
  padding: 2px 8px; cursor: pointer; font-size: 12px; }
.pn { color: var(--muted); font-size: 11.5px; }
.toggles { display: grid; grid-template-columns: 1fr 1fr; gap: 4px; margin-top: 8px; align-items: start; }
.quick-choice { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; }
.more { background: none; border: none; color: var(--muted); cursor: pointer; padding: 3px 5px; }
.more:hover, .more:focus-visible { color: var(--accent); }
.quick-pop { grid-column: 1 / -1; }
.tg { background: var(--raised-2); border: 1px solid transparent; text-align: left; padding: 6px 8px; cursor: pointer;
  color: var(--muted); font: inherit; font-size: 12.5px; border-radius: var(--r-ctl);
  transition: background var(--t-fast) var(--ease), color var(--t-fast) var(--ease); }
.tg:hover, .tg:focus-visible { color: var(--text); background: var(--hover); }
.tg.on { color: var(--text); border-color: color-mix(in oklch, var(--acc) 40%, transparent);
  background: color-mix(in oklch, var(--acc) 10%, transparent); }
.quick-val { color: var(--muted); font-size: 11px; margin-left: 3px; font-family: var(--font); }
.tg.on .quick-val { color: var(--text-2); }
.fold { background: none; border: none; color: var(--muted); cursor: pointer;
  text-align: left; padding: 6px 6px 2px; font: inherit; font-size: 12px; }
.feat { color: var(--muted); font-size: 12px; padding: 0 6px; }
.ftoggles { display: grid; grid-template-columns: 1fr 1fr; gap: 2px; margin: 2px 0 4px; }
.pres { display: flex; gap: 6px; margin-top: 4px; }
</style>
