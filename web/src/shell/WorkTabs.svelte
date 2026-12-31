<!-- WorkTabs.svelte — the chat's work tabs: those with something in them, the
ones opened by hand, and "+" for the rest. Used by the header strip and by each
half of a split. -->
<script lang="ts">
import { tick } from "svelte";
import { Plus } from "@lucide/svelte";
import Menu from "./Menu.svelte";
import { WORKTABS, ui, workTabDomId, workPanelDomId } from "../lib/state.svelte";

let { pane, outer = false, selected, onSelect }: {
  pane: "a" | "b"; outer?: boolean; selected: string; onSelect: (tab: string) => void;
} = $props();

const side = $derived(pane === "a" ? "left" : "right");
const shown = $derived(WORKTABS.filter(([t]) => ui.tabsUsed.includes(t) || ui.tabsOpened.includes(t) || selected === t));
const rest = $derived(WORKTABS.filter(([t]) => !shown.some(([s]) => s === t)));

function add(tab: string) {
  if (!ui.tabsOpened.includes(tab)) ui.tabsOpened = [...ui.tabsOpened, tab];
  onSelect(tab);
}
async function keys(e: KeyboardEvent, tab: string) {
  if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
  e.preventDefault();
  const at = shown.findIndex(([t]) => t === tab);
  const next = shown[e.key === "Home" ? 0 : e.key === "End" ? shown.length - 1
    : (at + (e.key === "ArrowRight" ? 1 : -1) + shown.length) % shown.length]![0];
  onSelect(next);
  await tick();
  document.getElementById(workTabDomId(pane, next, outer))?.focus();
}
</script>

<span class="wtabs">
  {#if shown.length}
    <span class="list" role="tablist" aria-label={outer ? "work tabs" : `${side} pane work tabs`}>
      {#each shown as [t, label], i (t)}
        <button id={workTabDomId(pane, t, outer)} role="tab" aria-selected={selected === t}
                tabindex={selected === t || (!shown.some(([s]) => s === selected) && i === 0) ? 0 : -1}
                aria-controls={workPanelDomId(pane)} class:active={selected === t}
                aria-label={outer ? undefined : `${label} tab (${side})`}
                onclick={() => onSelect(selected === t ? "" : t)} onkeydown={(e) => keys(e, t)}
                title={outer ? `${label} tab` : `${label} tab in the ${side} pane`}>{label}</button>
      {/each}
    </span>
  {/if}
  {#if rest.length}
    <Menu label={outer ? "open another tab" : `open another tab (${side})`} title="Open another tab" buttonClass="tab-add">
      {#snippet button()}<Plus size={14} />{/snippet}
      {#snippet items(close)}
        {#each rest as [t, label] (t)}
          <button role="menuitem" onclick={() => { close(); add(t); }}>{label}</button>
        {/each}
      {/snippet}
    </Menu>
  {/if}
</span>

<style>
.wtabs { display: flex; align-items: center; gap: 4px; margin-left: 10px; min-width: 0; }
.list { display: flex; gap: 4px; min-width: 0; overflow-x: auto; scrollbar-width: none; }
.list button { flex: none; background: none; border: 1px solid transparent; color: var(--muted);
  border-radius: var(--r-ctl); padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12.5px; }
.list button:hover, .list button:focus-visible { color: var(--text); background: var(--hover); }
.list button.active { color: var(--text); background: var(--press); }
:global(.tab-add) { display: grid; place-items: center; width: 26px; height: 26px; border: none; border-radius: var(--r-ctl);
  background: none; color: var(--muted); cursor: pointer; }
:global(.tab-add:hover) { background: var(--hover); color: var(--text); }
</style>
