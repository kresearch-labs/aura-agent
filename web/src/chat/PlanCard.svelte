<!-- Read and change it, start it, then watch each step get done.
-->
<script lang="ts">
  import { fetchApi } from "../lib/api";
  import { NO_PLAN, type Plan, type PlanChange } from "../lib/plan";
  import { ui } from "../lib/state.svelte";
  import PlanSteps from "./PlanSteps.svelte";

  let { chatId, running, ready, finished = null, onStart, onAsk, onCheck, onHide }: {
    chatId: string; running: boolean; ready: boolean;
    finished?: { unchecked: string[] } | null;
    onStart: () => void; onAsk: () => void; onCheck: () => void; onHide: () => void } = $props();

  let plan = $state<Plan>(NO_PLAN);
  let editing = $state(false), busy = $state(false), folded = $state(false), fault = $state(""), starting = $state(false);
  let reads = 0, failed = false;
  const draft = $derived(plan.state === "draft" && !starting);
  const shown = $derived(plan.total > 0 && !!plan.title
    && (draft ? ready && !running : plan.state === "open" || starting || plan.state === "done" && !!finished));

  async function read() {
    const mine = ++reads, chat = chatId;
    const r = await fetchApi(`/api/v1/chats/${chat}/todo`, { headers: { "X-Aura-App": "1" } }).catch(() => null);
    const got = r?.ok ? await r.json().catch(() => null) as Plan | null : null;
    if (mine === reads && chat === chatId && got) plan = got;
  }
  $effect(() => { void chatId; plan = NO_PLAN; editing = false; folded = false; fault = ""; starting = false; });
  $effect(() => { if (plan.state !== "draft") starting = false; });
  $effect(() => { void chatId; void ui.panelGen; void ready; void running; void finished; void read(); });

  async function post(path: string, body: unknown): Promise<string> {
    const r = await fetchApi(`/api/v1/chats/${chatId}/${path}`, {
      method: "POST", headers: { "X-Aura-App": "1", "Content-Type": "application/json" }, body: JSON.stringify(body),
    }).catch(() => null);
    return r?.ok ? "" : (await r?.json().catch(() => null))?.error || "That didn't work. Try again.";
  }
  async function change(c: PlanChange): Promise<boolean> {
    if (busy) return false;
    busy = true;
    fault = await post("plan", c);
    await read();
    failed = !!fault;
    busy = false;
    if (!fault) ui.panelGen++;
    return !fault;
  }
  async function start() {
    // A step still being typed is saved when its field is left
    (document.activeElement as HTMLElement | null)?.blur?.();
    while (busy) await new Promise((next) => setTimeout(next, 30));
    if (failed) { failed = false; return; }      // Said below; a second press starts it as it is
    editing = false;
    starting = true;                             // Until the engine has it as started
    onStart();
  }
</script>

{#if shown}
  <section class="plan" aria-label={draft ? "the plan is ready" : "the plan"}>
    <header>
      <span class="qt">{plan.title}</span>
      <span class="where">{draft ? `Plan · ${plan.total} step${plan.total === 1 ? "" : "s"}` : `${plan.done} of ${plan.total} done`}</span>
      {#if !draft}
        <button class="fold" aria-expanded={!folded} onclick={() => { folded = !folded; }}>{folded ? "Show" : "Hide"}</button>
      {/if}
    </header>
    {#if !draft}
      <progress max={plan.total} value={plan.done} aria-label="steps done"></progress>
    {/if}
    {#if !folded}
      <div class="body" class:tight={running}><PlanSteps {plan} {editing} {busy} onChange={change} /></div>
      {#if finished?.unchecked.length}
        <div class="qa">{finished.unchecked.length === 1 ? "1 step was" : `${finished.unchecked.length} steps were`} not checked.</div>
      {/if}
      <div class="qb">
        {#if draft}
          <button class="main" onclick={() => void start()}>Start</button>
          <button onclick={() => { editing = !editing; }}>{editing ? "Done editing" : "Edit"}</button>
          <button onclick={onAsk}>Ask for changes</button>
        {:else if plan.state === "open"}
          <button onclick={() => { editing = !editing; }}>{editing ? "Done editing" : "Edit"}</button>
        {:else}
          {#if finished?.unchecked.length}<button class="main" onclick={onCheck}>Check them</button>{/if}
          <button onclick={onHide}>Close</button>
        {/if}
        <button class="file" title={plan.file} onclick={async () => { fault = await post("command", { line: "/plan open" }); }}>Open file</button>
      </div>
      {#if fault}<div class="qa" role="alert">{fault}</div>{/if}
    {/if}
  </section>
{/if}

<style>
.plan { margin: 4px 28px 10px 58px; max-width: 830px; display: grid; gap: 10px; padding: 14px 16px; background: var(--raised);
  border: 1px solid var(--line-strong); border-radius: 12px; }
header { display: flex; align-items: baseline; gap: 10px; }
.where { margin-left: auto; flex: none; font-size: 12.5px; color: var(--text-2); font-variant-numeric: tabular-nums; }
.fold { flex: none; padding: 0; font: inherit; font-size: 12.5px; color: var(--text-2); background: none; border: 0; cursor: pointer; }
.fold:hover { color: var(--text); }
progress { display: block; width: 100%; height: 4px; appearance: none; border: 0; border-radius: 4px; overflow: hidden; background: var(--line); }
progress::-webkit-progress-bar { background: var(--line); }
progress::-webkit-progress-value { background: var(--ok); }
progress::-moz-progress-bar { background: var(--ok); }
.body { max-height: 46vh; overflow: auto; }
.body.tight { max-height: 26vh; }
.qb button.file { margin-left: auto; color: var(--text-2); border-color: transparent; }
</style>
