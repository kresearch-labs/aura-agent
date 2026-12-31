<!-- cards/Addon.svelte — B.9. Add-on needed: name · version · source · size · sha256 ✓;
Install runs through the engine after the yes; Not now. Nothing installs without the user. -->

<script lang="ts">
import { fetchApi } from "../../lib/api";
import { onMount } from "svelte";
let {
  id, hash, payload, onAnswer = () => {},
}: {
  id: string; hash?: string;
  payload: {
    name?: string; version?: string; source?: string; size?: string;
    sha256?: string; enables?: string[]; hash?: string;
  };
  onAnswer?: (choice: string) => void;
} = $props();

let answered = $state(false);
let pending = $state(false);
let answerError = $state("");
let cardEl = $state<HTMLElement>();
onMount(() => { cardEl?.focus(); });   // the card takes focus on arrival

async function pick(choice: string) {
  if (pending || answered) return;
  const requestId = id;
  const requestHash = hash || (payload as { hash?: string }).hash || "";
  pending = true;
  answerError = "";
  try {
    const r = await fetchApi(`/api/v1/requests/${requestId}`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ hash: requestHash, answer: choice }),
    });
    if (!r.ok) throw new Error("answer rejected");
    const currentHash = hash || (payload as { hash?: string }).hash || "";
    if (id !== requestId || currentHash !== requestHash) return;
    answered = true;
    onAnswer(choice);
    document.querySelector<HTMLTextAreaElement>(".field")?.focus();
  } catch {
    const currentHash = hash || (payload as { hash?: string }).hash || "";
    if (id === requestId && currentHash === requestHash) {
      answerError = "The answer was not accepted. Try again.";
    }
  } finally {
    pending = false;
  }
}
</script>

{#if answered}
  <div class="ans mono">addon: {payload.name} — answered</div>
{:else}
  <div class="card" bind:this={cardEl} role="dialog" aria-label="add-on needed" tabindex="-1">
    <div class="title">Add-on needed: {payload.name}</div>
    <div class="meta mono">
      {#if payload.version}<span>{payload.version}</span>{/if}
      {#if payload.source}<span>· {payload.source}</span>{/if}
      {#if payload.size}<span>· {payload.size}</span>{/if}
      {#if payload.sha256}<span class="ok">· sha256 ✓</span>{/if}
    </div>
    {#if payload.enables?.length}
      <ul>{#each payload.enables as e}<li>enables: {e}</li>{/each}</ul>
    {/if}
    <div class="btns">
      <button class="acc" onclick={() => pick("install")} disabled={pending}>Install</button>
      <button class="no" onclick={() => pick("not now")} disabled={pending}>Not now</button>
    </div>
    {#if answerError}<div class="answererr" role="alert">{answerError}</div>{/if}
  </div>
{/if}

<style>
.card { border: 1px solid var(--line-strong); border-radius: 6px; padding: 10px 12px; margin: 6px 0; background: var(--raised); }
.title { font-weight: 600; margin-bottom: 4px; }
.meta { color: var(--muted); font-size: 12px; margin-bottom: 6px; }
.ok { color: var(--ok); }
ul { margin: 6px 0 0; padding-left: 18px; color: var(--text-2); font-size: 13px; }
.btns { margin-top: 8px; display: flex; gap: 8px; }
.acc { background: var(--accent); color: var(--on-accent); border: none; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.no { background: transparent; border: 1px solid var(--line-strong); color: var(--text-2); border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.ans, .note { color: var(--muted); padding: 4px 0; font-size: 12.5px; }
</style>
