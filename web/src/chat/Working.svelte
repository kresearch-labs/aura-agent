<!-- Working.svelte — the last line of a running reply: what Aura does now, with
the newest words of it. Never still while a task runs. -->

<script module lang="ts">
export type Live = {
  since?: number;                                              // the turn's start, ms; unknown when joined midway
  writing?: { words: string; tail: string[]; since: number };  // a step the model is still writing
  waiting?: boolean;                                           // a card waits for the person
  checking?: boolean;                                          // the answer above is being checked
  stopping?: boolean;
};
</script>

<script lang="ts">
let { label, since, base = 0, words = "", code = [], still = false, open = $bindable(false) }: {
  label: string; since?: number; base?: number; words?: string; code?: string[]; still?: boolean; open?: boolean } = $props();
let now = $state(Date.now());
$effect(() => {
  now = Date.now();
  const t = setInterval(() => { now = Date.now(); }, 1000);
  return () => clearInterval(t);
});
const secs = $derived(since == null ? null : Math.round(base + Math.max(0, now - since) / 1000));
const took = $derived(secs == null ? "" : secs < 60 ? `${secs}s` : `${Math.floor(secs / 60)}m ${secs % 60}s`);
// Some model servers (Ollama) hand a whole step over at once: its thinking ends and
// nothing comes until the step is ready. Say so, don't call it thinking.
let heard = $state(Date.now());
$effect(() => { void words; heard = Date.now(); });
const shown = $derived(words && now - heard > 3000 ? "Preparing the next step" : label);
// The newest words, from the start of a word; the box shows the last lines of them
const newest = $derived((words.length > 600 ? words.slice(-600).replace(/^\S*\s/, "") : words).replace(/\n\s*\n/g, "\n").trimEnd());
</script>

<div class="working">
  {#snippet line()}<i class="dot" class:still aria-hidden="true"></i><span class="label" class:still>{shown}</span>{#if took}<span class="took">{took}</span>{/if}{/snippet}
  {#if words}
    <button class="now" aria-expanded={open} title={open ? "Show only the newest words" : "Show all of its thinking"}
            onclick={() => (open = !open)}>{@render line()}<span class="took" aria-hidden="true">{open ? "▾" : "▸"}</span></button>
  {:else}
    <div class="now">{@render line()}</div>
  {/if}
  {#if code.length}
    <pre class="code mono" aria-hidden="true">{code.join("\n")}</pre>
  {:else if open && words}
    <pre class="all">{words}</pre>
  {:else if newest.trim()}
    <div class="words" aria-hidden="true"><div>{newest}</div></div>
  {/if}
</div>

<style>
.working { margin: 6px 0 12px; }
.now { display: flex; align-items: center; gap: 9px; font-size: 13.5px; line-height: 1.5; }
button.now { padding: 0; border: 0; background: none; font-family: inherit; text-align: left; cursor: pointer; }
.dot { width: 8px; height: 8px; margin: 0 2px; border-radius: 50%; background: var(--acc); flex: none; animation: beat 1.2s ease-in-out infinite; }
.label { color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; animation: breathe 1.8s ease-in-out infinite; }
.dot.still, .label.still { animation: none; }
.took { color: var(--muted); font-size: 12.5px; font-variant-numeric: tabular-nums; }
.words { display: flex; flex-direction: column; justify-content: flex-end; height: 6.4em; overflow: hidden;
  margin: 8px 0 0 5px; padding-left: 15px; border-left: 2px solid var(--line-2);
  color: var(--text-2); font-size: 13px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere;
  mask-image: linear-gradient(to bottom, transparent, #000 2em); }
.all { margin: 8px 0 0 5px; padding-left: 15px; border-left: 2px solid var(--line-2); max-height: 320px; overflow: auto;
  color: var(--text-2); font: inherit; font-size: 13px; line-height: 1.6; white-space: pre-wrap; overflow-wrap: anywhere; }
.code { margin: 8px 0 0 5px; padding: 8px 15px; border-left: 2px solid var(--line-2); background: var(--raised);
  border-radius: 0 var(--r-ctl) var(--r-ctl) 0; color: var(--text-2); font-size: 12px; line-height: 1.6; overflow: hidden; white-space: pre; }
@keyframes beat { 50% { opacity: .35; transform: scale(.75); } }
@keyframes breathe { 50% { opacity: .6; } }
</style>
