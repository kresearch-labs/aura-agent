<!-- Menu.svelte — a button that opens a small menu. Esc, a click outside or a
choice closes it; arrows walk the items; focus returns to the button. -->
<script lang="ts">
import { tick, type Snippet } from "svelte";

let { label, title = "", buttonClass = "", side = "down", float = false, button, items, onOpen = () => {} }: {
  label: string; title?: string; buttonClass?: string; side?: "down" | "up"; float?: boolean;   // float: over a scrolling list, not cut off by it
  button: Snippet; items: Snippet<[() => void]>; onOpen?: () => void;
} = $props();

let open = $state(false);
let root = $state<HTMLElement>();
let trigger = $state<HTMLButtonElement>();
let panel = $state<HTMLElement>();

function rows(): HTMLElement[] {
  return [...(root?.querySelectorAll<HTMLElement>("[role^=menuitem]") ?? [])];
}
async function toggle() {
  open = !open;
  if (!open) return;
  onOpen();
  await tick();
  const box = panel?.getBoundingClientRect(), at = trigger?.getBoundingClientRect();
  if (float && panel && box && at) {
    panel.style.left = `${Math.max(8, Math.min(at.left, window.innerWidth - box.width - 8))}px`;
    panel.style.top = `${at.bottom + 4 + box.height > window.innerHeight ? Math.max(8, at.top - 4 - box.height) : at.bottom + 4}px`;
  }
  rows()[0]?.focus();
}
function close() { open = false; trigger?.focus(); }
function keys(e: KeyboardEvent) {
  if (!open) return;
  if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); close(); return; }
  const list = rows();
  const at = list.indexOf(document.activeElement as HTMLElement);
  const step = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
  if (!step || at === -1) return;
  e.preventDefault();
  list[(at + step + list.length) % list.length]?.focus();
}
function outside(e: Event) {
  if (open && !root?.contains(e.target as Node)) open = false;
}
</script>

<svelte:window onpointerdown={outside} onscrollcapture={(e) => { if (float && open && !panel?.contains(e.target as Node)) open = false; }} />
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="menuroot" bind:this={root} onkeydown={keys}>
  <button bind:this={trigger} class={buttonClass} aria-haspopup="menu" aria-expanded={open}
          aria-label={label} title={title || label} onclick={toggle}>{@render button()}</button>
  {#if open}
    <div bind:this={panel} class="menu" class:up={side === "up"} class:float role="menu" aria-label={label}>{@render items(close)}</div>
  {/if}
</div>

<style>
.menuroot { position: relative; display: inline-grid; }
.menu { position: absolute; left: 0; top: calc(100% + 6px); z-index: 30; min-width: 230px; max-height: 60vh;
  overflow: auto; padding: 6px; border: 1px solid var(--line-2); border-radius: var(--r-card);
  background: var(--raised); box-shadow: var(--pop); display: grid; gap: 1px; }
.menu.float { position: fixed; min-width: 190px; }
.menu.up { top: auto; bottom: calc(100% + 6px); }
.menu :global([role^="menuitem"]) { display: flex; align-items: center; gap: 10px; width: 100%; padding: 8px 10px;
  border: none; border-radius: var(--r-ctl); background: none; color: var(--text); font: inherit; font-size: 13px;
  text-align: left; cursor: pointer; }
.menu :global([role^="menuitem"]:hover), .menu :global([role^="menuitem"]:focus-visible) { background: var(--hover); outline: none; }
.menu :global(.tick) { margin-left: auto; color: var(--acc); }
.menu :global(.sub) { display: block; color: var(--muted); font-size: 12px; }
.menu :global(hr) { width: 100%; border: none; border-top: 1px solid var(--line); margin: 4px 0; }
.menu :global(.cut) { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
