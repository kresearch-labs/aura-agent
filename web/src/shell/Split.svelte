<!-- Split.svelte: Ctrl+\ splits the centre into two panes, each with
its own work-tab selection (left = ui.workTab, right = ui.workTabB); Ctrl+\
again collapses back to the single pane. The divider keeps a proportional
split while both panes retain their independent work-tab selections. -->

<script lang="ts">
import { onMount } from "svelte";
import { matchesKey } from "../lib/keys";
import { ui, toggleSplit } from "../lib/state.svelte";
import CentrePane from "./CentrePane.svelte";

// Owns its keybinding (matchesKey, one source of truth) so the App's
// globalKeys table and this component can't double-fire the toggle.
function splitKeys(e: KeyboardEvent) {
  if (matchesKey(e, "Ctrl+\\")) {
    toggleSplit();
    e.preventDefault();
  }
}
onMount(() => {
  window.addEventListener("keydown", splitKeys);
  return () => {
    window.removeEventListener("keydown", splitKeys);
    releaseDrag?.();
  };
});

let splitEl = $state<HTMLDivElement>();
let leftPercent = $state(50);
let releaseDrag: (() => void) | null = null;
function clampPercent(value: number) { return Math.max(15, Math.min(85, value)); }
function resizeDivider(e: MouseEvent) {
  const bounds = splitEl?.getBoundingClientRect();
  if (!bounds?.width) return;
  leftPercent = clampPercent((e.clientX - bounds.left) / bounds.width * 100);
  e.preventDefault();
}
function startDividerDrag(e: MouseEvent) {
  releaseDrag?.();
  const move = (event: MouseEvent) => resizeDivider(event);
  const up = () => releaseDrag?.();
  releaseDrag = () => {
    window.removeEventListener("mousemove", move);
    window.removeEventListener("mouseup", up);
    releaseDrag = null;
  };
  window.addEventListener("mousemove", move);
  window.addEventListener("mouseup", up);
  resizeDivider(e);
}
function dividerKeys(e: KeyboardEvent) {
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  leftPercent = clampPercent(leftPercent + (e.key === "ArrowRight" ? 2 : -2));
  e.preventDefault();
}
</script>

{#if ui.splitOpen}
  <div class="split" bind:this={splitEl}
       style={`grid-template-columns: minmax(0, ${leftPercent}fr) 6px minmax(0, ${100 - leftPercent}fr)`}>
    <section class="pane" aria-label="left pane">
      <CentrePane pane="a" localBar />
    </section>
    <div class="divider" role="slider" aria-label="resize chat panes"
         aria-orientation="horizontal" aria-valuemin={15} aria-valuemax={85}
         aria-valuenow={Math.round(leftPercent)} tabindex="0"
         onmousedown={startDividerDrag} onkeydown={dividerKeys}></div>
    <section class="pane" aria-label="right pane">
      <CentrePane pane="b" localBar />
    </section>
  </div>
{:else}
  <CentrePane pane="a" />
{/if}

<style>
.split { display: grid; height: 100%;
  min-height: 0; }
.pane { min-width: 0; min-height: 0; overflow: hidden; }
.divider { background: var(--line); height: 100%; cursor: col-resize; }
.divider:hover, .divider:focus-visible { background: var(--line-strong); outline: none; }
</style>
