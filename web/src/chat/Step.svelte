<!-- Step.svelte — a per-tool line (B.5) and its expander. -->

<script module lang="ts">
/** "Run npm test" while it runs, "Ran npm test" after. A failed one didn't: "Write a.py". */
export function stepName(s: Step): string {
  return s.words ? s.words[s.status === "running" || s.status === "failed" ? 0 : 1] : s.verb;
}
/** "Running: npm test", for the line under the reply while a step runs. */
export function stepNow(s: Step): string {
  const on = stepOn(s).split("\n")[0];
  if (!s.words) return on ? `Working: ${on}` : "Working";
  const ing = s.words[0].replace(/^\w+/, (v) =>
    (/^[^aeiou]*[aeiou][bdgmnpt]$/i.test(v) ? v + v.at(-1) : v.replace(/([^e])e$/, "$1")) + "ing");
  return on ? `${ing}: ${on}` : ing;
}
export const stepOn = (s: Step): string => s.words ? s.words[2] : s.object;

export type Step = {
  id: string;
  verb: string;
  object: string;
  words?: [string, string, string];   // while it runs, once done, what on
  status: "running" | "ok" | "failed" | "empty";
  started: number;
  ended?: number;
  output?: string;
  progress?: string;                  // while it runs: what it is doing now
  short_diff?: { added: number; removed: number; path: string; lines?: string[] };
};

</script>

<script lang="ts">
import { ui } from "../lib/state.svelte";

let { step, groupOf = 0, onShowAll }: { step: Step; groupOf?: number; onShowAll?: (step: Step) => void } = $props();
let openOut = $state(false);
let openAll = $derived(ui.expandOutputs);   // Ctrl+O opens every output

function statusMark(s: Step): string {
  return s.status === "running" ? "●" : s.status === "ok" ? "✓" : s.status === "empty" ? "–" : "✗";
}
function colour(s: Step): string {
  return s.status === "running" ? "accent" : s.status === "ok" ? "ok" : s.status === "empty" ? "muted" : "err";
}
let now = $state(Date.now());
$effect(() => {
  if (step.status !== "running") return;
  now = Date.now();
  const t = setInterval(() => { now = Date.now(); }, 1000);
  return () => clearInterval(t);
});
function timeText(s: Step): string {
  if (s.ended && s.started) { const dt = s.ended - s.started; return dt < 1000 ? `${dt}ms` : `${Math.round(dt / 1000)}s`; }
  const secs = s.status === "running" && s.started ? Math.round((now - s.started) / 1000) : 0;
  return secs > 0 ? `${secs}s` : "";
}
const diffPreview = $derived((step.short_diff?.lines ?? []).slice(0, 12));
function showAllOutput() { onShowAll?.(step); }
</script>

<div class="step" data-status={step.status}>
  <button class="line mono" onclick={() => (openOut = !openOut)}
          aria-label={`${stepName(step)} ${stepOn(step)}${step.status === "failed" ? ", failed" : ""}`}
          title={step.status === "empty" ? "It ended without finding everything. Click for output" : "click for output"}>
    <span class="mark" class:live={step.status === "running"} style:color={`var(--${colour(step)})`}>{statusMark(step)}</span>
    <span class="vo" class:accent={["edit", "write"].includes(step.verb)}>{stepName(step)}&nbsp;&nbsp;{stepOn(step)}</span>
    {#if step.short_diff}
      <span class="chip mono">+{step.short_diff.added} −{step.short_diff.removed}</span>
    {/if}
    <span class="time" title="took">{timeText(step)}</span>
  </button>
  {#if step.status === "running" && step.progress}
    <div class="progress mono">{step.progress}</div>
  {/if}
  {#if groupOf > 1}
    <div class="group-note mono" aria-label="grouped">read {groupOf} files</div>
  {/if}
  {#if diffPreview.length}
    <div class="small-diff mono" role="region" aria-label="small diff">
      {#each diffPreview as line}
        <div class:added={line.startsWith("+")} class:removed={line.startsWith("-")}>{line}</div>
      {/each}
    </div>
  {/if}
  {#if (openOut || openAll) && step.output}
    {@const lines = step.output.split("\n")}
    {@const outText = lines.length > 40 ? lines.slice(0, 40).join("\n") + "\n" : lines.join("\n")}
    <pre class="out mono" role="region" aria-label="step output">{outText}</pre>
    {#if lines.length > 40 && onShowAll}
      <button class="show-output mono" onclick={showAllOutput}>show all in tab</button>
    {/if}
  {/if}
</div>

<style>
.step { padding: 2px 0; }
.line { display: flex; align-items: baseline; gap: 8px; width: 100%;
  background: none; border: none; cursor: pointer; padding: 2px 4px;
  font: inherit; color: var(--text-2); text-align: left; }
.line:hover, .line:focus-visible { background: var(--raised); }
.mark { width: 12px; flex: none; text-align: center; }
.mark.live { animation: beat 1.2s ease-in-out infinite; }
.vo { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.progress { margin: 1px 0 4px 24px; color: var(--muted); font-size: 12px;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
@keyframes beat { 50% { opacity: .35; transform: scale(.75); } }
.time { color: var(--muted); font-size: 11px; }
.group-note { color: var(--muted); font-size: 11.5px; padding-left: 16px; }
.small-diff { margin: 2px 0 2px 20px; padding: 4px 8px; background: var(--bg);
  border-left: 2px solid var(--line); overflow-x: auto; font-size: 12px; }
.small-diff .added { color: var(--ok); background: var(--ok-bg); }
.small-diff .removed { color: var(--err); background: var(--err-bg); }
.out { background: var(--raised); border-left: 2px solid var(--line-strong);
  margin: 2px 0 2px 20px; padding: 6px 10px; white-space: pre-wrap; color: var(--text-2); font-size: 12px; max-height: 400px; overflow: auto; }
.show-output { margin-left: 20px; padding: 2px 0; border: 0; background: none;
  color: var(--accent); cursor: pointer; font-size: 11.5px; }
</style>
