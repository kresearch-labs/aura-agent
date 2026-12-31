<!-- NotifyAsk.svelte: the permission for browser notifications is
asked with OUR card first (never the browser's own prompt out of nowhere). -->

<script lang="ts">
import { ui } from "../lib/state.svelte";

async function allow() {
  try {
    if (typeof Notification !== "undefined" && Notification.permission === "default")
      await Notification.requestPermission();
  } catch { /* no Notification support — the panel still carries everything */ }
  ui.notifyAskOpen = false;
}
</script>

{#if ui.notifyAskOpen}
  <div class="ask" role="dialog" aria-label="allow notifications">
    <span class="t">Aura can nudge you when the window is hidden — allow notifications?</span>
    <button class="acc" onclick={allow}>Allow</button>
    <button class="dis" onclick={() => (ui.notifyAskOpen = false)}>Not now</button>
  </div>
{/if}

<style>
.ask { position: fixed; bottom: 40px; left: 50%; transform: translateX(-50%);
  background: var(--raised); border: 1px solid var(--line-strong); border-radius: 8px;
  padding: 10px 14px; display: flex; gap: 10px; align-items: center; z-index: 55;
  box-shadow: 0 10px 40px rgba(0, 0, 0, 0.25); }
.t { color: var(--text-2); font-size: 12.5px; }
.acc { background: var(--accent); color: var(--on-accent); border: none;
  border-radius: 4px; padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12px; }
.dis { background: none; border: 1px solid var(--line-strong); color: var(--text-2);
  border-radius: 4px; padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12px; }
</style>
