<!-- Queue.svelte — above the box: "runs next", "then:" lines, cut off at one
line each (B.7). A row click takes it back into the composer. -->

<script lang="ts">
let { items = [] as string[], kinds = [] as string[], onTakeBack = () => {} }: { items?: string[];
  kinds?: string[];
  onTakeBack?: () => void } = $props();
</script>

{#if items.length}
<div class="queue" aria-label="queued inputs">
  {#each items as text, i (i + text.slice(0, 12))}
    <button class="row mono" title={text} onclick={onTakeBack}>
      <span class="k">{i > 0 ? "then:" : kinds[0] === "pending" ? "runs next:" : "Aura reads this next:"}</span>
      <span class="v">{text}</span>
      <span class="tb">take back ↑</span>
    </button>
  {/each}
</div>
{/if}

<style>
.queue { padding: 6px 24px 2px; color: var(--muted); font-size: 12.5px; }
.row { display: flex; gap: 8px; overflow: hidden; white-space: nowrap;
  text-overflow: ellipsis; }
.k { flex-shrink: 0; color: var(--accent); }
</style>
