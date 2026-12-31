<!-- RightPanel.svelte — B.10: switches (live settings) + the eight data
sections. Fed by ui.panelGen (bus bumps) and ui.currentChatId; Ctrl+J and the
waiting-badge from 4.5 stay. -->

<script lang="ts">
import { comboWords } from "../lib/keys";
import { PanelRightClose, PanelRightOpen } from "@lucide/svelte";
import { fetchApi } from "../lib/api";
import { ui, persist, panelShown, togglePanel } from "../lib/state.svelte";
import { onMount } from "svelte";
import Switches from "../panel/Switches.svelte";
import Sections from "../panel/Sections.svelte";

let waiting = $state(0);
let settings = $state<Record<string, string>>({});
let settingsGeneration = 0;

onMount(() => {
  let stop = false;
  const poll = async () => {
    try {
      const r = await fetchApi("/api/v1/requests", { headers: { "X-Aura-App": "1" } });
      const data = r.ok ? await r.json() : { open: [] };
      waiting = data.open?.length ?? 0;
    } catch { waiting = 0; }
    if (!stop) setTimeout(poll, 5000);
  };
  void poll();
  return () => { stop = true; };
});

let settingsFor = "";
async function loadSettings() {
  const generation = ++settingsGeneration;
  const cid = ui.currentChatId;
  if (settingsFor !== cid) { settings = {}; ui.statusModel = ""; settingsFor = cid; }
  if (!cid) return;
  try {
    const r = await fetchApi(`/api/v1/chats/${cid}/settings`, {
      headers: { "X-Aura-App": "1" } });
    const data = r.ok ? await r.json() : null;
    if (generation !== settingsGeneration || cid !== ui.currentChatId) return;
    if (data) {
      settings = data;
      const m = (settings as Record<string, unknown>).model;
      if (typeof m === "string") ui.statusModel = m;   // the status bar's model line
    }
  } catch {
    if (generation === settingsGeneration && cid === ui.currentChatId) settings = {};
  }
}

// refetch when the chat changes or a turn touches the chat
$effect(() => {
  void ui.currentChatId;
  void ui.panelGen;
  void loadSettings();
});

const shown = $derived(panelShown());
</script>

{#if shown}
  <aside class="rpanel" class:overlay={ui.narrowLeft} aria-label="right panel">
    <section class="rsection grow" aria-label="sections">
      <Sections
        chatId={ui.currentChatId}
        gen={ui.panelGen}
        activity={ui.activity}
        checks={ui.lastRunEnd ?? { receipt: "", proof: null, missing: [] }}>
        {#snippet switches()}
          <section class="rsection" aria-label="switches">
            <h2 class="rtitle">Switches</h2>
            <Switches settings={settings} onApplied={() => { void loadSettings(); ui.panelGen++; }} />
          </section>
        {/snippet}
      </Sections>
    </section>
  </aside>
{/if}

<button class="rpanel-toggle" class:shut={!shown || ui.narrowLeft} title={`right panel (${comboWords("Ctrl+J")})`} aria-label={`toggle right panel${waiting > 0 ? `, ${waiting} waiting request${waiting === 1 ? "" : "s"}` : ""}`}
  onclick={togglePanel}>{#if shown}<PanelRightClose size={14} strokeWidth={1.75} />{:else}<PanelRightOpen size={14} strokeWidth={1.75} />{/if}{#if waiting > 0}<span class="badge" aria-label="waiting requests">{waiting}</span>{/if}</button>

<style>
.rpanel { background: var(--sheet); overflow: auto; margin: 8px 8px 0 0;
  border-radius: var(--r-panel); box-shadow: 0 0 0 1px var(--line);
  width: 300px; display: flex; flex-direction: column; }
/* Below the top bar, so the bar and this panel's own button stay in reach. */
.rpanel.overlay { position: fixed; right: 0; top: 60px; margin-top: 0; bottom: 28px; z-index: 20;
  width: min(300px, calc(100vw - 44px)); box-shadow: -12px 0 32px rgba(0, 0, 0, .18); }
.rsection { padding: 14px 14px 10px; }
.rsection.grow { padding: 0; }
.rtitle { color: var(--text); font: 600 13.5px/1.3 var(--display); margin: 2px 0 8px; }
.badge { background: var(--warn); color: var(--on-accent); border-radius: 999px;
  font-size: 10.5px; padding: 0 5px; margin-left: 4px; vertical-align: super; }
/* Beside the open panel; at the window edge when it is closed or lies over the chat. */
.rpanel-toggle.shut { right: 20px; }
/* In the top bar at the sheet's right edge, beside the open panel or the window edge. */
.rpanel-toggle { position: fixed; right: 328px; top: 20px; border-radius: var(--r-ctl);
  background: transparent; border: none; color: var(--muted);
  width: 28px; height: 28px; cursor: pointer; padding: 0; z-index: 6; display: grid; place-items: center;
  opacity: .7; transition: opacity var(--t-fast) var(--ease), color var(--t-fast) var(--ease); }
.rpanel-toggle:hover { opacity: 1; color: var(--text); background: var(--hover); }
</style>
