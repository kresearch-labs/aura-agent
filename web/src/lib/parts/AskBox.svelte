<!-- The one "are you sure?" box: the question, what happens, the exact thing,
     and buttons that say what they do. Only for what can't be undone, costs
     money, leaves this computer or changes it. Everything else just happens,
     with Undo (lib/undo.svelte.ts) where something would be lost. -->
<script lang="ts">
  import type { Snippet } from "svelte";
  import { ask } from "../ask";
  let { label, title, about = "", exact = "", yes, no = "Cancel", also, danger = false, busy = false,
        yesLabel, noLabel, onyes, onno, onalso, children }: {
    label: string; title: string; about?: string; exact?: string; yes: string; no?: string; also?: string;
    danger?: boolean; busy?: boolean; yesLabel?: string; noLabel?: string;
    onyes: () => unknown; onno: () => unknown; onalso?: () => unknown; children?: Snippet;
  } = $props();
</script>

<div class="ecard askbox" use:ask role="alertdialog" aria-label={label} tabindex="-1">
  <div class="qt">{title}</div>
  {#if about}<div class="qa">{about}</div>{/if}
  {#if exact}<pre class="qx">{exact}</pre>{/if}
  {@render children?.()}
  <div class="qb">
    <button class="accb main" class:danger aria-label={yesLabel} disabled={busy} onclick={() => void onyes()}>{yes}</button>
    {#if also}<button disabled={busy} onclick={() => void onalso?.()}>{also}</button>{/if}
    <button class="dis" aria-label={noLabel} disabled={busy} onclick={() => void onno()}>{no}</button>
  </div>
</div>
