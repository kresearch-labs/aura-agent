<!-- SideAnswer.svelte — /btw: a question beside the work and its one answer.
Shown here only; it is never part of the chat. -->

<script lang="ts">
import Markdown from "./Markdown.svelte";

let { question, answer = "", error = "", started, onClose }: {
  question: string; answer?: string; error?: string; started: number; onClose: () => void;
} = $props();
let now = $state(Date.now());
let copied = $state(false);
const waiting = $derived(!answer && !error);
$effect(() => {
  if (!waiting) return;
  const t = setInterval(() => { now = Date.now(); }, 1000);
  return () => clearInterval(t);
});
async function copy() {
  try { await navigator.clipboard.writeText(answer); copied = true; setTimeout(() => (copied = false), 1500); } catch {}
}
</script>

<section class="side" aria-label="side answer">
  <header><span class="q">{question}</span>
    {#if answer}<button onclick={copy}>{copied ? "Copied" : "Copy"}</button>{/if}
    <button onclick={onClose} aria-label="close the side answer">{waiting ? "Stop" : "Close"}</button></header>
  <div class="a" aria-live="polite">
    {#if error}<span class="bad">No answer: {error}</span>
    {:else if waiting}<span class="dim">Answering… {Math.max(0, Math.round((now - started) / 1000))}s</span>
    {:else}<Markdown src={answer} />{/if}
  </div>
  <footer>A side answer. It isn't added to this chat.</footer>
</section>

<style>
.side { margin: 6px 24px; border: 1px solid var(--line-2); border-radius: var(--r-card);
  background: var(--raised); padding: 10px 14px; font-size: 13.5px; max-width: 890px; }
header { display: flex; gap: 8px; align-items: baseline; }
.q { flex: 1; min-width: 0; font-weight: 600; overflow-wrap: anywhere; }
header button { background: none; border: 1px solid var(--line-2); border-radius: var(--r-ctl); cursor: pointer;
  color: var(--text-2); font: inherit; font-size: 12px; padding: 2px 9px; }
header button:hover { color: var(--text); background: var(--hover); }
.a { max-height: 34vh; overflow: auto; }
.dim, footer { color: var(--muted); font-size: 12px; }
.bad { color: var(--err); }
</style>
