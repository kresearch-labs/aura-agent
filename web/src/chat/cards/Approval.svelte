<!-- Nothing permanent — Uses the request hash-gated canonical answer endpoint.
-->

<script lang="ts">
import { fetchApi } from "../../lib/api";
import { onMount } from "svelte";

let {
  id, chat, hash, payload,
  onAnswer = () => {},
}: {
  id: string; chat: string; hash?: string;
  payload: {
    words?: string; target?: string; can_always?: boolean; diff?: string[];
    kind?: string; hash?: string; shown_target?: string;
    why?: string; detail?: string; hint?: string;
  };
  onAnswer?: (value: string | Record<string, string>, reason?: string) => void;
} = $props();

let answered = $state<string | null>(null);
let answeredReason = $state("");
let pending = $state(false);
let answerError = $state("");
let reason = $state("");
let askWhy = $state(false);
let cardEl = $state<HTMLElement>();
const focusNow = (el: HTMLElement) => el.focus();

const words = $derived(payload.words ?? "");
const target = $derived(payload.target ?? "");
const shownTarget = $derived(payload.shown_target || target);
const canAlways = $derived(payload.can_always !== false);
const diffLines = $derived(payload.diff ?? []);

onMount(() => {
  cardEl?.focus();
});

async function answer(choice: string, why = "") {
  if (pending || answered) return;
  const requestId = id;
  const requestHash = hash || (payload as { hash?: string }).hash || "";
  pending = true;
  answerError = "";
  try {
    const r = await fetchApi(`/api/v1/requests/${requestId}`, {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ hash: requestHash, answer: choice, reason: why }),
    });
    if (!r.ok) throw new Error(`request failed (${r.status})`);
    const currentHash = hash || (payload as { hash?: string }).hash || "";
    if (id !== requestId || currentHash !== requestHash) return;
    answered = choice === "deny" ? "not allowed" : choice === "always" ? "allowed from now on" : "allowed";
    answeredReason = why;
    onAnswer(choice, why);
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

function answerKey(e: KeyboardEvent) {
  if ((e.key === "Enter" || e.key === " ") && (e.ctrlKey || e.metaKey || e.altKey)) {
    e.preventDefault();
  }
}

function answerClick(e: MouseEvent, choice: string) {
  if (e.ctrlKey || e.metaKey || e.altKey) {
    e.preventDefault();
    return;
  }
  void answer(choice);
}

function keyCmd(e: KeyboardEvent) {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if ((e.target as HTMLElement | null)?.closest("input, textarea, select, [contenteditable]")) return;
  if (e.key === "y" || e.key === "1") void answer("once");
  else if (e.key === "a" || e.key === "2") { if (canAlways) void answer("always"); }
  else if (e.key === "n") askWhy = true;
}
</script>

<div class="card" bind:this={cardEl} role="alertdialog" aria-label="approval needed" onkeydown={keyCmd} tabindex="-1">
  {#if answered}
    <div class="answered mono">{answered === "not allowed" ? "✗" : "✓"} {answered}: {target || words}{#if answered === "not allowed" && answeredReason} — “{answeredReason}”{/if}</div>
  {:else}
    <div class="title">Approval needed: {words || "an action"}</div>
    <div class="meta">
      <span class="risk">{payload.kind || "needs your OK"}</span>
      {#if shownTarget}<span class="target mono">{shownTarget}</span>{/if}
    </div>
    {#each [payload.detail, payload.why && `why: ${payload.why}`, payload.hint] as line}
      {#if line}<div class="more">{line}</div>{/if}
    {/each}
    {#if diffLines.length}
      <pre class="diff mono" role="region" aria-label="diff preview">{diffLines.join("\n")}</pre>
    {/if}
    <div class="btns">
      <button class="yes acc" disabled={pending} onkeydown={answerKey} onclick={(e) => answerClick(e, "once")}>Yes <kbd>y</kbd></button>
      {#if canAlways}
        <button class="yes acc" disabled={pending} onkeydown={answerKey} onclick={(e) => answerClick(e, "always")}>Yes, and don't ask again for {target || "this"} <kbd>a</kbd></button>
      {/if}
      <button class="no" onclick={() => askWhy = true}>No — tell Aura what to do <kbd>n</kbd></button>
      <a class="why" title="how-this-works" href="#/safety">why?</a>
    </div>
    {#if answerError}<div class="answererr" role="alert">{answerError}</div>{/if}
    {#if askWhy}
      <div class="whyline">
        <input class="rin mono" bind:value={reason} use:focusNow placeholder="What to do instead (you can leave this empty)" aria-label="no-reason"
               onkeydown={(e) => { if (e.ctrlKey || e.metaKey || e.altKey) return; if (e.key === "Enter") answer("deny", reason); }} />
        <button class="no" disabled={pending} onclick={() => answer("deny", reason)}>Say no <kbd>Enter</kbd></button>
      </div>
    {/if}
  {/if}
</div>

<style>
.card { border: 1px solid var(--accent); border-radius: 6px; padding: 10px 12px;
  margin: 6px 0; background: var(--raised); outline: none; }
.title { font-weight: 600; color: var(--text); margin-bottom: 4px; }
.meta { display: flex; gap: 10px; margin-bottom: 8px; color: var(--muted); font-size: 12.5px; }
.risk { color: var(--warn); }
.target { color: var(--text-2); overflow-wrap: anywhere; }
.diff { background: var(--bg); border: 1px solid var(--line);
  border-radius: 4px; padding: 6px 8px; font-size: 12px; max-height: 200px; overflow: auto; margin: 6px 0; }
.btns { display: flex; gap: 8px; flex-wrap: wrap; }
.btns .acc { background: var(--accent); color: var(--on-accent); border: none; border-radius: 4px; padding: 3px 10px; cursor: pointer; }
.btns .acc:hover { filter: brightness(1.06); }
.no { background: transparent; border: 1px solid var(--line-strong); color: var(--text-2); border-radius: 4px; padding: 3px 10px; cursor: pointer; }
.btns .why { background: none; border: none; color: var(--muted); cursor: pointer; font-size: 12px; }
kbd { background: var(--bg); color: var(--text); border: 1px solid var(--line); border-radius: 3px; padding: 0 4px; font-size: 11px; }
.whyline { margin-top: 8px; display: flex; gap: 8px; }
.rin { flex: 1; min-width: 0; background: var(--bg); border: 1px solid var(--line-strong); color: var(--text); border-radius: 4px; padding: 6px 8px; font: inherit; }
.answered { color: var(--ok); padding: 4px 0; }
.more { color: var(--muted); font-size: 12.5px; margin-bottom: 6px; overflow-wrap: anywhere; }
</style>
