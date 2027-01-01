<script lang="ts">
  import { clearDid, takeBack, undone } from "../lib/undo.svelte";
</script>
<div class="undoline" class:on={!!undone.text} role="status" aria-live="polite">
  {#if undone.text}
    <span>{undone.text}</span>
    <button class="u" onclick={() => void takeBack()}>Undo</button>
    <button class="x" aria-label="close" onclick={clearDid}>✕</button>
  {/if}
</div>
<style>
.undoline { position: fixed; left: 50%; bottom: 44px; transform: translateX(-50%); z-index: 57; display: none;
  align-items: center; gap: 12px; max-width: calc(100vw - 32px); padding: 9px 10px 9px 16px; font-size: 13px;
  background: var(--raised); color: var(--text); border: 1px solid var(--line-strong); border-radius: 12px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, .3); }
.undoline.on { display: flex; }
button { background: none; border: 0; font: inherit; cursor: pointer; border-radius: var(--r-ctl); padding: 4px 8px; }
.u { color: var(--accent); font-weight: 600; }
.x { color: var(--muted); }
button:hover { background: var(--bg); }
</style>
