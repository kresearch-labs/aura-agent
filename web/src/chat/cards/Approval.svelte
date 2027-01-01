<!-- The permission card. The engine writes it (ask_card.py): the question, what
     happens, the exact thing, the choices. This only draws it and sends back the
     choice's id. -->
<script lang="ts">
import { fetchApi } from "../../lib/api";
import { onMount } from "svelte";

type Choice = { id: string; label: string; tone?: string };
let {
  id, chat, hash, payload,
  onAnswer = () => {},
}: {
  id: string; chat: string; hash?: string;
  payload: {
    card?: { title: string; about?: string; exact?: string; choices: Choice[] };
    words?: string; target?: string; can_always?: boolean; diff?: string[];
    hash?: string; shown_target?: string; no_window?: boolean;
    why?: string; detail?: string; hint?: string;
  };
  onAnswer?: (value: string | Record<string, string>, reason?: string) => void;
} = $props();

// Keys and clicks that were on their way when the card came are not an answer
const SETTLE_MS = 500;
let ready = $state(false);
let answered = $state<{ label: string; ok: boolean; reason: string } | null>(null);
let pending = $state(false);
let answerError = $state("");
let instead = $state("");
let cardEl = $state<HTMLElement>();

const card = $derived(payload.card ?? {
  title: `${payload.words || "Allow this"}?`, about: payload.why, exact: payload.shown_target || payload.target,
  choices: [{ id: "once", label: "Allow once", tone: "main" },
            ...(payload.can_always ? [{ id: "always", label: "Always, for exactly this" }] : []),
            { id: "deny", label: "Don't allow" }] as Choice[],
});
const choices = $derived(card.choices.filter((c) => !(c.id === "other" && payload.no_window)));
const ALLOWS = ["once", "chat", "always", "copy", "box"];

onMount(() => {
  // Someone in the middle of a sentence keeps the keyboard
  const at = document.activeElement as HTMLInputElement | null;
  if (!(at?.matches("input, textarea, [contenteditable]") && (at.value || at.textContent))) cardEl?.focus();
  const t = setTimeout(() => ready = true, SETTLE_MS);
  return () => clearTimeout(t);
});

async function answer(choice: Choice, why = "") {
  if (pending || answered || !ready) return;
  const requestId = id;
  const now = () => hash || payload.hash || "";
  const requestHash = now();
  pending = true;
  answerError = "";
  try {
    const r = await fetchApi(`/api/v1/requests/${requestId}`, {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ hash: requestHash, answer: choice.id, reason: why }),
    });
    if (!r.ok) throw new Error(`request failed (${r.status})`);
    if (id !== requestId || now() !== requestHash) return;
    answered = { label: why ? "Not this" : choice.label, ok: ALLOWS.includes(choice.id), reason: why };
    onAnswer(choice.id, why);
    document.querySelector<HTMLTextAreaElement>(".field")?.focus();
  } catch {
    if (id === requestId && now() === requestHash) answerError = "The answer was not accepted. Try again.";
  } finally {
    pending = false;
  }
}
const tell = () => { if (instead.trim()) void answer({ id: "deny", label: "" }, instead.trim()); };

const held = (e: KeyboardEvent | MouseEvent) => e.ctrlKey || e.metaKey || e.altKey;
function pick(e: MouseEvent, c: Choice) {
  if (held(e)) { e.preventDefault(); return; }
  void answer(c);
}
function keyCmd(e: KeyboardEvent) {
  if (held(e)) { if (e.key === "Enter" || e.key === " ") e.preventDefault(); return; }
  if ((e.target as HTMLElement | null)?.closest("input, textarea, select, [contenteditable]")) return;
  const c = choices[Number(e.key) - 1];
  if (c) { e.preventDefault(); void answer(c); }
}
</script>

{#if answered}
  <div class="answered" class:no={!answered.ok}>{answered.ok ? "✓" : "✗"} {card.title} <b>{answered.label}</b>{#if answered.reason} — “{answered.reason}”{/if}</div>
{:else}
  <div class="card" bind:this={cardEl} role="alertdialog" aria-label="approval needed" onkeydown={keyCmd} tabindex="-1">
    <div class="qt">{card.title}</div>
    {#if card.about}<div class="qa">{card.about}</div>{/if}
    {#if payload.diff?.length}
      <div class="qa mono">{payload.shown_target || payload.target}</div>
      <pre class="qx" role="region" aria-label="diff preview">{payload.diff.join("\n")}</pre>
    {:else if card.exact}<pre class="qx" role="region" aria-label="exactly this">{card.exact}</pre>{/if}
    {#each [payload.detail, payload.hint] as line}{#if line}<div class="qa">{line}</div>{/if}{/each}
    <div class="qb">
      {#each choices as c, i (c.id)}
        <button class={c.tone ?? ""} disabled={pending} title={`press ${i + 1}`} onclick={(e) => pick(e, c)}>{c.label}</button>
      {/each}
    </div>
    <div class="instead">
      <input bind:value={instead} disabled={pending} placeholder="Or tell Aura what to do instead" aria-label="what to do instead"
             onkeydown={(e) => { if (e.key === "Enter" && !held(e) && !e.isComposing) tell(); }} />
      {#if instead.trim()}<button class="send" disabled={pending} onclick={tell}>Send</button>{/if}
    </div>
    {#if answerError}<div class="answererr" role="alert">{answerError}</div>{/if}
  </div>
{/if}

<style>
.card { display: grid; gap: 10px; padding: 14px 16px; margin: 8px 0; outline: none;
  background: var(--raised); border: 1px solid var(--line-strong); border-radius: 12px; }
.instead { display: flex; gap: 8px; }
.instead input { flex: 1; min-width: 0; padding: 7px 10px; font: inherit; font-size: 13px; color: var(--text);
  background: var(--bg); border: 1px solid var(--line); border-radius: 8px; }
.send { padding: 6px 14px; font: inherit; font-size: 13px; cursor: pointer; color: var(--text);
  background: none; border: 1px solid var(--line-strong); border-radius: 8px; }
.answered { padding: 4px 0; font-size: 13px; color: var(--ok); }
.answered.no { color: var(--muted); }
</style>
