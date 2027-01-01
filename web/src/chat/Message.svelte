<!-- Message.svelte — one stream row. B.3:
- user message: right-side block on --raised, max 80% — text + chips for attach.
- Aura answer: left, full width, markdown, no bubble.
- notes/notes lines the quiet kind.
Uses the block cache (lib/stream.ts) so finished blocks never re-tokenise. -->

<script lang="ts">
import { blocksOf } from "../lib/stream";
import Markdown from "./Markdown.svelte";
import { clockTime } from "../lib/clock";
import CodeBlock from "./Code.svelte";
import Step, { stepName, stepNow, stepOn } from "./Step.svelte";
import type { Step as StepType } from "./Step.svelte";
import Working from "./Working.svelte";
import type { Live } from "./Working.svelte";

export type Msg = {
  seq: number;
  role: string;                 // user | assistant
  by: string | null;            // "user" | "aura" — flag on notes
  text: string;
  review?: "found" | "clean";   // what a code review said: its own card, never part of an answer
  plain?: boolean;              // a command's own output: shown line by line, not as markdown
  ts?: number;                   // seconds; older shared history may omit it
  steps?: StepType[];           // the phase-5 step render
  reasoning?: string;           // raw stream-owned reasoning; not model answer text
  reasoningStartedAt?: number;  // live reasoning start, milliseconds; omitted from old history
  reasoningSecs?: number;       // elapsed reasoning at turn_done, not total turn duration
  footer?: string;              // run end (B.7?)
  corrected?: boolean;          // the final check put this answer in place of the first one
  attachments?: { name: string; chip: string; note: string }[];
  [key: symbol]: unknown;         // local optimistic-row metadata
};

let { msg, streaming, live = {}, onShowOutput, onFix, continued = false }: { msg: Msg; streaming?: boolean; live?: Live; onShowOutput?: (step: StepType) => void; onFix?: () => void; continued?: boolean } = $props();
// Every reply is Aura's: a restored record may carry no "by", or the plain role name.
const speaker = $derived(msg.by && msg.by !== "aura" && msg.by !== "assistant" ? msg.by : "Aura");

// Only the thinking counts: the clock stops while a step runs or words arrive
const thinking = $derived(!!streaming && msg.reasoningStartedAt != null);
const thoughtSecs = $derived(Math.round(msg.reasoningSecs ?? 0));
let thoughtOpen = $state(false);
let copied = $state(false);
async function copyAnswer() {
  try { await navigator.clipboard.writeText(msg.text); copied = true; setTimeout(() => (copied = false), 1500); } catch {}
}

// Folded by default: one line + the active step; expand folds in place.
let stepsOpen = $state(false);

// blocksOf now ALSO carries the block's own markdown source (needed for
// rendering: our Markdown component takes a source string, not a node).
let blocks = $derived(blocksOf(msg.text, !!streaming));
let currentSteps = $derived(msg.steps ?? []);
const activeStep = $derived(currentSteps.filter((s) => s.status === "running").at(-1));
// While it works every step shows as it happens; a long list keeps its newest
const NEWEST = 5;
const hidden = $derived(streaming && !stepsOpen ? Math.max(0, currentSteps.length - NEWEST) : 0);

function isCode(b: { src: string } | null): boolean {
  return !!b && /^\s*(`{3,}|~{3,})/.test(b.src);
}
function codeLang(b: { src: string } | null): string {
  if (!b) return "text";
  const m = b.src.trimStart().match(/^(?:`{3,}|~{3,})[ \t]*([\w+#.-]+)/);
  return m ? m[1] : "text";
}
function codeRaw(b: { src: string } | null): string {
  if (!b) return "";
  return b.src.trimStart().replace(/^(?:`{3,}|~{3,})[^\n]*\n?/, "").replace(/(?:^|\n)[ \t]*(?:`{3,}|~{3,})[ \t]*$/, "");
}

function timeLabel(seconds: number | undefined): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "";
  return clockTime(seconds * 1000);
}
const stamp = $derived(timeLabel(msg.ts));

function isRead(step: StepType): boolean {
  return step.verb === "read" || step.verb === "read_file" || step.verb.endsWith(".read");
}
function readGroupSize(index: number): number {
  const steps = msg.steps ?? [];
  if (!isRead(steps[index])) return 0;
  let first = index;
  while (first > 0 && isRead(steps[first - 1])) first--;
  if (first !== index) return 0; // one label for the run, every call stays inspectable
  let end = index + 1;
  while (end < steps.length && isRead(steps[end])) end++;
  return end - first;
}
</script>

<div class="msg" data-role={msg.role} data-by={msg.by} data-streaming={streaming ? 1 : 0}>
  {#if msg.role === "user"}
    <div class="rowbox user">
      <div class="who you">{msg.by === "aura" ? "note" : "you"}{#if stamp} · {stamp}{/if}</div>
      <div class="utext">{msg.text}</div>
      {#if msg.attachments?.length}
        <div class="chips">
          {#each msg.attachments as att}
            <span class="chip mono" title={att.note}>{att.chip}</span>
          {/each}
        </div>
      {/if}
    </div>
  {:else}
    <div class="rowbox aiart" class:revcard={!!msg.review}>
      <div class="who ai" class:cont={continued}><img class="mark" src="./aura-logo-64.png" alt="" aria-hidden="true" /><span class="name">{speaker}</span>{#if stamp}<span class="time"> · {stamp}</span>{/if}</div>
      {#if msg.footer}<div class="note mono">{msg.footer}</div>{/if}
      {#if msg.reasoning && !thinking}
        <details class="thinking" bind:open={thoughtOpen}>
          <summary>{msg.reasoningSecs != null ? `Thought for ${thoughtSecs}s` : "Thinking"}</summary>
          {#if thoughtOpen}<pre>{msg.reasoning}</pre>{/if}
        </details>
      {/if}
      {#if currentSteps.length && streaming}
        <div class="steps-acc" aria-label="steps">
          {#if currentSteps.length > NEWEST}
            <button class="stepfold" aria-expanded={stepsOpen} onclick={() => stepsOpen = !stepsOpen}>
              {stepsOpen ? "Show only the newest steps" : `${hidden} earlier step${hidden === 1 ? "" : "s"}`}
              <span aria-hidden="true">{stepsOpen ? "▾" : "▸"}</span>
            </button>
          {/if}
          {#each currentSteps as s, i (s.id)}
            {#if i >= hidden}<Step step={s} groupOf={readGroupSize(i)} onShowAll={onShowOutput} />{/if}
          {/each}
        </div>
      {:else if currentSteps.length}
        {@const finished = currentSteps.filter((s) => s.status !== "running").length}
        {@const failed = currentSteps.filter((s) => s.status === "failed").length}
        <div class="steps-acc" aria-label="steps">
          <button class="stepfold" aria-expanded={stepsOpen}
                  onclick={() => stepsOpen = !stepsOpen}>
            {finished} / {currentSteps.length} steps complete
            {failed ? ` · ${failed} failed` : ""}
            {activeStep ? ` · ${stepName(activeStep)} ${stepOn(activeStep)}` : ""}
            <span aria-hidden="true">{stepsOpen ? "▾" : "▸"}</span>
          </button>
          {#if stepsOpen}
            {#each currentSteps as s, i (s.id)}
              <Step step={s} groupOf={readGroupSize(i)} onShowAll={onShowOutput} />
            {/each}
          {:else if activeStep}
            <Step step={activeStep} onShowAll={onShowOutput} />
          {/if}
        </div>
      {/if}
      {#if msg.review}<h3 class="revhead">Code review</h3>{/if}
      {#if msg.plain}
        <pre class="cmdout">{msg.text}</pre>
      {:else}
      {#each blocks as b (b.key)}
        {#if isCode(b)}
          <CodeBlock code={codeRaw(b)} lang={codeLang(b)} />
        {:else}
          <div class="md"><Markdown src={b.src} /></div>
        {/if}
      {/each}
      {#if streaming}
        {#if live.stopping}
          <Working label="Stopping" />
        {:else if live.waiting}
          <Working label="Waiting for your answer" still />
        {:else if live.checking}
          <Working label="Checking the answer" />
        {:else if live.writing}
          <Working label={live.writing.words} since={live.writing.since} code={live.writing.tail} />
        {:else if thinking}
          <Working label="Thinking" since={msg.reasoningStartedAt} base={msg.reasoningSecs ?? 0} words={msg.reasoning} bind:open={thoughtOpen} />
        {:else if activeStep}
          <Working label={stepNow(activeStep)} since={activeStep.started} />
        {:else}
          <Working label="Working" since={live.since} />
        {/if}
      {/if}
      {#if msg.corrected}<div class="note">Corrected after checking it against what you said</div>{/if}
      {#if msg.review === "found" && onFix}<button class="revfix" onclick={onFix}>Fix these</button>{/if}
      {#if msg.text.trim() && !streaming}
        <button class="copyall" onclick={copyAnswer} aria-label="copy this answer">{copied ? "Copied" : "Copy"}</button>
      {/if}
      {/if}
    </div>
  {/if}
</div>

<style>
/* Teams-style conversation: Aura's turns carry the logo and a clear name; the
   person's turn is a soft bubble; secondary details stay quiet. */
.msg { display: flex; gap: 12px; padding: 12px 46px 12px 28px; }
.rowbox.revcard { border: 1px solid var(--line); border-radius: var(--r-big); padding: 12px 16px; margin: 6px 0 0 30px;
  max-width: 830px; background: var(--raised-2); }
.revhead { margin: 0 0 6px; font-size: 14px; font-weight: 600; color: var(--text); }
.revfix { margin: 4px 0 6px; padding: 6px 14px; border-radius: var(--r-ctl); border: 1px solid var(--line);
  background: var(--raised-2); color: var(--text); font: inherit; font-size: 13px; cursor: pointer; }
.revfix:hover, .revfix:focus-visible { background: var(--hover); }
.copyall { background: none; border: none; cursor: pointer; color: var(--muted); font: inherit; font-size: 12px;
  padding: 2px 8px; border-radius: var(--r-ctl); position: relative; left: -8px; }
.copyall:hover, .copyall:focus-visible { color: var(--text); background: var(--hover); }
.rowbox.user { margin-left: auto; margin-right: 30px; max-width: min(78%, 720px); background: var(--raised-2);
  padding: 10px 14px; border-radius: var(--r-big) var(--r-big) 6px var(--r-big);
  box-shadow: var(--shadow); }
.rowbox.aiart { flex: 1; min-width: 0; max-width: 860px; }
.who { color: var(--muted); font-size: 12px; }
.who.you { margin-bottom: 2px; }
.who.ai { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.who.ai .mark { width: 22px; height: 22px; object-fit: contain; }
.who.ai .name { color: var(--text); font: 600 14px/1 var(--display); }
.who.ai .time { color: var(--muted); }
/* Later parts of the same reply drop the repeated name (still read by screen readers). */
.who.ai.cont { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.msg:has(.who.ai.cont) { padding-top: 0; }
.rowbox.aiart > :global(*:not(.who)) { margin-left: 30px; }
.rowbox.revcard > :global(*:not(.who)) { margin-left: 0; }
.cmdout { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font-family: var(--mono, monospace);
  font-size: 13px; line-height: 1.55; color: var(--text-2); }
.utext { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 14.5px; line-height: 1.55; color: var(--text); }
.note { color: var(--muted); font-size: 12.5px; }
.thinking { margin: 4px 0 10px; border-left: 2px solid var(--line-2); padding-left: 12px; }
.thinking summary { color: var(--muted); cursor: pointer; font-size: 12.5px; }
.thinking pre { color: var(--text-2); white-space: pre-wrap; overflow-wrap: anywhere; max-height: 320px;
  overflow: auto; margin: 6px 0; font: inherit; font-size: 13px; line-height: 1.6; }
.chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.chip { background: var(--raised); border: 1px solid var(--line); border-radius: var(--r-pill);
  padding: 1px 10px; font-size: 12px; color: var(--text-2); }
.steps-acc { margin: 2px 0 12px; }
.stepfold { display: inline-flex; align-items: center; gap: 6px; background: var(--raised-2);
  border: 1px solid var(--line); border-radius: var(--r-pill); cursor: pointer; color: var(--text-2);
  font: inherit; font-size: 12.5px; text-align: left; padding: 3px 12px; margin-bottom: 6px;
  transition: border-color var(--t-fast) var(--ease), color var(--t-fast) var(--ease); }
.stepfold:hover, .stepfold:focus-visible { color: var(--text);
  border-color: color-mix(in oklch, var(--acc) 40%, transparent); }
</style>
