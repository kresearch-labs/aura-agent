
<script lang="ts">
import { fetchApi } from "../../lib/api";
import { onMount } from "svelte";
import { ui } from "../../lib/state.svelte";

let {
  id, hash, payload,
  onAnswer = () => {},
}: {
  id: string; hash?: string;
  payload: {
    question?: string; options?: string[]; multi?: boolean; free?: boolean;
    recommend?: string; current?: string; timeout_s?: number; hash?: string;
  };
  onAnswer?: (answer: string | string[]) => void;
} = $props();

let picked = $state<string | string[] | null>(payload.multi ? [] : "");
let own = $state("");
let answered = $state(false);
let acceptedAnswer = $state<string | string[]>("");
let pending = $state(false);
let answerError = $state("");
let cardEl = $state<HTMLElement>();
onMount(() => { cardEl?.focus(); });   // the card takes focus on arrival
let expired = $state(false);

const opts = $derived(payload.options ?? []);
const single = $derived(!payload.multi);

function toggle(opt: string, tick: boolean) {
  if (single) { picked = tick ? opt : null; return; }
  picked = (picked ?? "").includes(opt) ? (picked as string[]).filter((o) => o !== opt) : [...(picked as string[]), opt];
}

async function submit() {
  const ans = own || picked;
  if (!ans || (Array.isArray(ans) && !ans.length)) return;
  await answer(ans);
}
async function answer(ans: unknown) {
  if (pending || answered) return;
  const requestId = id;
  const requestHash = hash || (payload as { hash?: string }).hash || "";
  pending = true;
  answerError = "";
  try {
    const r = await fetchApi(`/api/v1/requests/${requestId}`, {
      method: "POST",
      headers: { "X-Aura-App": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ hash: requestHash, answer: ans }),
    });
    if (!r.ok) throw new Error("answer rejected");
    // Clearing or replacing the parent request invalidates this operation.
    // Test stable identity before touching live hash/payload props again.
    if (id !== requestId || requestHash !== (hash || (payload as { hash?: string }).hash || "")) return;
    answered = true;
    acceptedAnswer = ans as string | string[];
    onAnswer(acceptedAnswer);
    document.querySelector<HTMLTextAreaElement>(".field")?.focus();
  } catch {
    if (id === requestId && requestHash === (hash || (payload as { hash?: string }).hash || "")) {
      answerError = "The answer was not accepted. Try again.";
    }
  } finally {
    pending = false;
  }
}
async function cancel() {
  // _ctx_choose maps an empty answer to None: the caller's deliberate cancel,
  // not a refusal to ever build this request again. Repeated pickers need it.
  await answer("");
}

function numKey(e: KeyboardEvent) {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); void cancel(); return; }
  const n = Number(e.key);
  if (!Number.isInteger(n) || n < 1 || n > opts.length) return;
  if (single) picked = opts[n - 1];
  else toggle(opts[n - 1], !(picked as string[]).includes(opts[n - 1]));
  e.preventDefault();
}
function spaceTick(e: KeyboardEvent) {
  if (e.key !== " " || single) return;
  if (e.ctrlKey || e.metaKey || e.altKey) e.preventDefault();
}
function clickOption(e: MouseEvent, opt: string) {
  if (e.ctrlKey || e.metaKey || e.altKey) {
    e.preventDefault();
    return;
  }
  if (single) picked = opt;
  else toggle(opt, !(picked as string[]).includes(opt));
}
function enterSend(e: KeyboardEvent) {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key !== "Enter") return;
  submit();
  e.preventDefault();
}
function actionKey(e: KeyboardEvent) {
  if ((e.key === "Enter" || e.key === " ") && (e.ctrlKey || e.metaKey || e.altKey)) {
    e.preventDefault();
  }
}
function actionClick(e: MouseEvent, action: () => void | Promise<void>) {
  if (e.ctrlKey || e.metaKey || e.altKey) {
    e.preventDefault();
    return;
  }
  void action();
}
$effect(() => {
  if (payload.timeout_s) setTimeout(() => expired = true, (payload.timeout_s ?? 0) * 1000);
});
let remaining = $derived(payload.timeout_s);
</script>

{#if answered}
  <div class="answered mono">answered: {Array.isArray(acceptedAnswer) ? acceptedAnswer.join(" · ") : acceptedAnswer}</div>
{:else if expired}
  <div class="note mono">(no answer — Aura continues on its own)</div>
{:else}
  <div class="card" bind:this={cardEl} role="alertdialog" aria-label="question" onkeydown={numKey} tabindex="-1">
    <div class="q">{payload.question}</div>
    {#if opts.length}
      <div class="opts" role="group" aria-label="options">
        {#each opts as opt, i}
          <button class="opt" class:sel={single ? picked === opt : (picked as string[]).includes(opt)}
                  onkeydown={spaceTick} onclick={(e) => clickOption(e, opt)}>
            <span class="num mono">{i + 1}</span><span class="otext">{opt}</span>
            {#if payload.recommend === opt}<span class="rec">recommended</span>
            {:else if payload.current === opt}<span class="rec">in use</span>{/if}
          </button>
        {/each}
      </div>
    {/if}
    {#if payload.free}
      <input class="own mono" bind:value={own} placeholder="Your own words"
             aria-label="your own words" onkeydown={enterSend} />
    {/if}
    <div class="btns">
      <button class="send acc" onkeydown={actionKey} onclick={(e) => actionClick(e, submit)} disabled={pending || (!own && (!picked || (Array.isArray(picked) && picked.length === 0)))}>
        send ⏎
      </button>
      <button class="cancel" onkeydown={actionKey} onclick={(e) => actionClick(e, cancel)} disabled={pending} title="don't answer this question">cancel esc</button>
      {#if payload.timeout_s}<span class="mtimer mono">{remaining}s</span>{/if}
    </div>
    {#if answerError}<div class="answererr" role="alert">{answerError}</div>{/if}
  </div>
{/if}

<style>
.card { border: 1px solid var(--line-strong); border-radius: 6px; padding: 10px 12px;
  margin: 6px 0; background: var(--raised); outline: none; }
.q { color: var(--text); margin-bottom: 8px; }
.opts { display: grid; gap: 4px; }
.opt { display: flex; gap: 8px; align-items: center; background: transparent; border: 1px solid var(--line); border-radius: 4px; padding: 6px 8px; cursor: pointer; text-align: left; color: var(--text-2); }
.opt:hover, .opt:focus-visible { background: var(--bg); }
.opt.sel { background: var(--ok-bg); border-color: var(--ok); color: var(--text); }
.num { color: var(--muted); width: 16px; }
.rec { margin-left: auto; color: var(--ok); font-size: 11.5px; }
.own { width: 100%; background: var(--bg); border: 1px solid var(--line-strong); border-radius: 4px; padding: 6px 8px; color: var(--text); margin-top: 8px; font: inherit; }
.btns { margin-top: 8px; display: flex; gap: 10px; align-items: center; }
.acc { background: var(--accent); color: var(--on-accent); border: none; border-radius: 4px; padding: 4px 12px; cursor: pointer; }
.mtimer { color: var(--muted); font-size: 12px; }
.cancel { background: none; border: 1px solid var(--line-strong); color: var(--text-2);
  border-radius: 4px; padding: 3px 10px; cursor: pointer; font: inherit; font-size: 12px; }
.answered { color: var(--ok); padding: 4px 0; }
.note { color: var(--muted); font-size: 12.5px; }
</style>
