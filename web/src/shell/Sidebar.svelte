<!-- Sidebar.svelte — the 240 px left pane showing the rail's view.
-->

<script lang="ts">
import { comboWords } from "../lib/keys";
import { ui, persist, sideShown, toggleSide } from "../lib/state.svelte";
import { SETTINGS_RAILS } from "../lib/settings-parts";
import { PanelLeftClose, PanelLeftOpen } from "@lucide/svelte";

function clamp(w: number) { return Math.max(180, Math.min(420, Math.round(w))); }

let dragging = $state(false);
let dragX = 0;
let startWidth = 0;

function onDown(e: MouseEvent) {
  dragging = true; dragX = e.clientX; startWidth = ui.sidebarWidth;
  const onMove = (ev: MouseEvent) => {
    if (!dragging) return;
    ui.sidebarWidth = clamp(startWidth + ev.clientX - dragX);
  };
  const onUp = () => {
    dragging = false;
    persist();
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
  };
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);
}

function reset() { ui.sidebarWidth = 240; persist(); }
function resizeKeys(e: KeyboardEvent) {
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    ui.sidebarWidth = clamp(ui.sidebarWidth + (e.key === "ArrowRight" ? 16 : -16));
  } else if (e.key === "Home") ui.sidebarWidth = 180;
  else if (e.key === "End") ui.sidebarWidth = 420;
  else if (e.key === "Enter" || e.key === " ") { reset(); e.preventDefault(); return; }
  else return;
  persist();
  e.preventDefault();
}
</script>

{#if sideShown()}
  <div class="sidebar-wrap">
    <nav class="sidebar" aria-label="sidebar"
         style:width={ui.sidebarWidth + "px"}>
      <slot />
    </nav>
    <button type="button" class="side-handle"
         aria-label="resize the sidebar: arrow keys resize; Enter or Space resets to 240 pixels" tabindex="0"
         onkeydown={resizeKeys}
         {@attach (el) => {
           const down = (ev: MouseEvent) => onDown(ev);
           const dbl = () => reset();
           el.addEventListener("mousedown", down);
           el.addEventListener("dblclick", dbl);
           return () => {
             el.removeEventListener("mousedown", down);
             el.removeEventListener("dblclick", dbl);
           };
         }}
         class:dragging></button>
  </div>
{/if}

<!-- Sits in the top bar at the sheet's left edge (never floating between panes). -->
<button class="side-toggle" title={`chat list (${comboWords("Ctrl+B")})`} aria-label="toggle sidebar"
  style:left={`${60 + ((sideShown()
    && ["chats", "projects", "commands", "capabilities", ...SETTINGS_RAILS].includes(ui.rail)) ? ui.sidebarWidth + 3 : 0) + 12}px`}
  onclick={toggleSide}>{#if !sideShown()}<PanelLeftOpen size={14} strokeWidth={1.75} />{:else}<PanelLeftClose size={14} strokeWidth={1.75} />{/if}</button>

<style>
.sidebar-wrap { display: flex; align-items: stretch; }
.sidebar-wrap .sidebar { background: transparent; overflow: auto; padding: 10px 8px 10px 2px;
  flex-shrink: 0; }
.side-handle { width: 3px; cursor: col-resize; flex-shrink: 0;
  border: 0; padding: 0; background: transparent; }
.side-handle:hover, .side-handle.dragging { background: var(--line-2); }
.side-toggle { position: fixed; top: 20px; border-radius: var(--r-ctl);
  background: transparent; border: none; color: var(--muted);
  width: 28px; height: 28px; cursor: pointer; padding: 0; z-index: 6; display: grid; place-items: center;
  opacity: .7; transition: opacity var(--t-fast) var(--ease), color var(--t-fast) var(--ease); }
.side-toggle:hover { opacity: 1; color: var(--text); background: var(--hover); }
</style>
