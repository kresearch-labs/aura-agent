<!-- OpenFolder.svelte — why a folder didn't open. -->
<script lang="ts">
import { places } from "../lib/places.svelte";
</script>

{#if places.fault}<div class="fault" role="alert">{places.fault}
  <button onclick={() => { places.fault = ""; }}>Dismiss</button></div>{/if}

<style>
.fault { padding: 8px 4px 0; color: var(--err); font-size: 12.5px; overflow-wrap: anywhere; }
.fault button { border: none; background: none; color: var(--text-2); font: inherit; text-decoration: underline; cursor: pointer; }
</style>
