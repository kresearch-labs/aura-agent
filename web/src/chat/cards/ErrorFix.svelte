<!-- cards/ErrorFix.svelte — B.9.5: a note arrowed at the engine.
"<what happened>" · "<why>" · one button named the fix · Not now. -->

<script lang="ts">
import { fetchApi } from "../../lib/api";
import { onMount } from "svelte";
let {
  id, hash, payload, onAnswer = () => {},
}: {
  id: string; hash?: string;
  payload: { what?: string; why?: string; fix?: string; fix_cmd?: string; hash?: string };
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
  <div class="ans mono">{payload.what || "it happened"} — answered</div>
{:else}
  <div class="card err" bind:this={cardEl} role="alert" aria-label="error" tabindex="-1">
    <div class="title">{payload.what || "something failed"}</div>
    {#if payload.why}<div class="why">{payload.why}</div>{/if}
    <div class="btns">
      {#if payload.fix}
        <button class="acc warn" onclick={() => pick(payload.fix!)} disabled={pending}>{payload.fix}</button>
      {:else}
        <button class="acc warn" onclick={() => pick("ok")} disabled={pending}>Ok</button>
      {/if}
      <button class="no" onclick={() => pick("not now")} disabled={pending}>Not now</button>
    </div>
    {#if answerError}<div class="answererr" role="alert">{answerError}</div>{/if}
  </div>
{/if}

<style>
.card { border: 1px solid var(--err); border-radius: 6px; padding: 10px 12px; margin: 6px 0; background: var(--err-bg); }
.title { color: var(--err); font-weight: 600; }
.why { color: var(--text-2); font-size: 13px; margin: 4px 0 6px; }
.btns { display: flex; gap: 8px; }
.acc { background: var(--warn); color: var(--bg); border: none; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.no { background: transparent; border: 1px solid var(--line-strong); color: var(--text-2); border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.ans { color: var(--muted); padding: 4px 0; }
</style>
