<!-- It reads like a quiet footnote under the last message, not a banner.
-->

<script lang="ts">
import type { TurnDoneWire as TurnDoneEvent } from "./ChatView.svelte";
import { receiptLines } from "../lib/words";

let { ev }: { ev: TurnDoneEvent } = $props();

const chips = $derived.by(() => {
  const out: string[] = [];
  if (ev.ok === true) out.push("done ✓");
  else if (ev.stopped === true) out.push("stopped");
  else if (ev.error) out.push("◆ error");
  else if (ev.ok === false || ev.missing?.length) out.push("failed");
  else out.push("done ✓");
  if (ev.tools) out.push(`${ev.tools} tool${ev.tools > 1 ? "s" : ""}`);
  if (ev.steps) out.push(`${ev.steps} step${ev.steps > 1 ? "s" : ""}`);
  if (ev.secs != null) out.push(ev.secs < 10 ? `${ev.secs}s` : `${Math.round(ev.secs)}s`);
  if (ev.tokens?.length === 2) {
    const [a, b] = ev.tokens;
    if (a + b) out.push(a + b >= 1000 ? `${((a + b) / 1000).toFixed(1)}k tokens` : `${a + b} tokens`);
  }
  if (ev.cost != null && ev.cost > 0) out.push(`$${ev.cost.toFixed(4)}`);
  return out;
});

const tokenWords = $derived(ev.tokens?.length === 2
  ? `sent to the model ${ev.tokens[0].toLocaleString()}, written by it ${ev.tokens[1].toLocaleString()}` : undefined);
const receipt = $derived(receiptLines(ev.report ?? [], ev.receipt ?? ""));
const proofLabel = $derived.by(() => {
  if (!ev.proof) return "";
  if (typeof ev.proof === "string") return ev.proof;
  if (typeof ev.proof === "object" && "status" in ev.proof
      && typeof (ev.proof as { status?: unknown }).status === "string") {
    return (ev.proof as { status: string }).status;
  }
  return JSON.stringify(ev.proof);
});
</script>

<div class="run-end" role="status" aria-label="turn summary">
  <span class="flags" title={tokenWords}>{chips.join(" · ")}</span>
  {#if proofLabel}<span class="check">checked: {proofLabel}</span>{/if}
  {#if ev.missing?.length}<span class="miss">not written (missing: {ev.missing.join(", ")})</span>{/if}
  {#if receipt.length}
    <details class="rec">
      <summary>receipt</summary>
      <ul>
        {#each receipt as line, i (i)}
          <li class:good={line.good}><span aria-hidden="true">{line.good ? "✓" : "!"}</span>{line.text}</li>
        {/each}
      </ul>
    </details>
  {/if}
</div>

<style>
/* The turn summary: one quiet pill row under the answer, not a terminal line. */
.run-end {
  margin: 4px 28px 8px 58px; padding: 7px 12px; font-size: 12.5px; color: var(--muted);
  display: flex; gap: 10px; align-items: center; flex-wrap: wrap;
  background: var(--raised); border: 1px solid var(--line); border-radius: var(--r-card);
  max-width: 830px;
}
.flags { color: var(--text-2); }
.rec { margin-left: auto; }
.rec summary { cursor: pointer; color: var(--acc); font-size: 12.5px; font-weight: 500; list-style: none; text-transform: capitalize; }
.rec summary::-webkit-details-marker { display: none; }
.rec[open] { flex-basis: 100%; margin-left: 0; }
.rec ul { margin: 8px 0 2px; padding: 10px 12px; list-style: none; background: var(--raised-2);
  border: 1px solid var(--line); border-radius: var(--r-ctl); color: var(--text); font-size: 13px; line-height: 1.7; }
.rec li { display: flex; gap: 8px; overflow-wrap: anywhere; }
.rec li span { color: var(--warn); }
.rec li.good span { color: var(--ok); }
.check { color: var(--ok); }
.miss { color: var(--warn); }
</style>
