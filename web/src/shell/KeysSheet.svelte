<!-- KeysSheet.svelte — the '?' overlay: every key from lib/keys.ts (minus
notes), grouped for reading, Esc closes. 4.8.2. -->

<script lang="ts">
import { KEYS, actionWords, comboWords, keyGroup } from "../lib/keys";
import { ui } from "../lib/state.svelte";
import { onMount } from "svelte";

let { onClose = () => {} }: { onClose?: () => void } = $props();
let dialog: HTMLDivElement;
let closeButton: HTMLButtonElement;

onMount(() => {
  const previous = document.activeElement as HTMLElement | null;
  closeButton.focus();
  const containFocus = (event: FocusEvent) => {
    if (!dialog.contains(event.target as Node)) closeButton.focus();
  };
  document.addEventListener("focusin", containFocus);
  return () => {
    document.removeEventListener("focusin", containFocus);
    previous?.focus();
  };
});

function sheetKey(e: KeyboardEvent) {
  if (e.key === "Tab") { closeButton.focus(); e.preventDefault(); return; }
  if (e.key === "Escape" || e.key === "?" || e.key === "Enter") { onClose(); e.preventDefault(); }
}
const grouped = $derived.by(() => {
  const groups: Record<string, typeof KEYS> = {};
  // Settings can swap which key sends
  const swap: Record<string, string> = ui.sendKey === "ctrl-enter" ? { Enter: "Ctrl+Enter", "Shift+Enter": "Enter" } : {};
  for (const row of KEYS) {
    const k = row.when === "in the message box" && swap[row.combo] ? { ...row, combo: swap[row.combo] } : row;
    const bucket = keyGroup(k);
    (groups[bucket] = groups[bucket] || []).push(k);
  }
  return groups;
});
</script>

<div class="sheet-backdrop" aria-hidden="true"></div>
<div class="sheet" role="dialog" aria-modal="true" aria-label="keyboard shortcuts" tabindex="-1"
     bind:this={dialog} onkeydown={sheetKey}>
  <div class="sheet-head">
    <h2>Shortcuts</h2>
    <button class="close" bind:this={closeButton} onclick={onClose} aria-label="close">esc</button>
  </div>
  {#each Object.entries(grouped) as [g, rows]}
    <h3 class="group">{g}</h3>
    <div class="rows">
      {#each rows as r}
        <div class="row">
          <span class="combo">{comboWords(r.combo)}</span>
          <span class="action">{actionWords(r)}{#if r.note}<span class="when">({r.note})</span>{/if}</span>
        </div>
      {/each}
    </div>
  {/each}
</div>

<style>
.sheet-backdrop { position: fixed; inset: 0; z-index: 39; background: transparent; }
.sheet { position: fixed; right: 16px; top: 16px; width: 380px; background: var(--raised);
  border: 1px solid var(--line); border-radius: 8px; padding: 16px; z-index: 40;
  max-height: calc(100vh - 32px); overflow: auto; outline: none; }
.sheet-head { display: flex; justify-content: space-between; align-items: center;
  margin-bottom: 12px; }
.sheet-head h2 { font-size: 16px; margin: 0; }
.close { background: none; border: 1px solid var(--line); border-radius: 4px; cursor: pointer;
  color: var(--muted); padding: 2px 10px; }
.group { color: var(--muted); font-size: 11.5px; text-transform: uppercase;
  letter-spacing: .04em; margin: 12px 0 6px; }
.row { display: flex; gap: 12px; padding: 3px 0; }
.combo { font-family: var(--font-mono); color: var(--text); min-width: 120px; }
.action { color: var(--text-2); }
.when { color: var(--muted); margin-left: 6px; font-size: 12px; }
</style>
