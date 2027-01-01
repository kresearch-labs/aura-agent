<!-- Phases other than the current one fold once the work has started.
-->
<script lang="ts">
  import StatusIcon from "../lib/parts/StatusIcon.svelte";
  import type { Plan, PlanChange, PlanStep } from "../lib/plan";

  let { plan, all = false, hideDone = false, editing = false, busy = false, onChange }: {
    plan: Plan; all?: boolean; hideDone?: boolean; editing?: boolean; busy?: boolean;
    onChange?: (change: PlanChange) => Promise<boolean> } = $props();

  let opened = $state<Record<number, boolean>>({});
  let adding = $state<Record<number, string>>({});
  const phases = $derived.by(() => {
    const names = plan.phases?.length ? plan.phases : [""];
    return names.map((name, n) => {
      const steps = plan.items.filter((s) => (s.phase ?? 0) === n);
      return { n, name, steps, done: steps.filter((s) => s.status === "done").length };
    });
  });
  const many = $derived(phases.length > 1);
  const isOpen = (n: number) => all || editing || !many || (opened[n] ?? (plan.state === "draft" || n === plan.phase));
  const visible = (steps: PlanStep[]) => hideDone && !many && !all ? steps.filter((s) => s.status !== "done") : steps;

  async function rename(step: PlanStep, field: HTMLTextAreaElement) {
    const text = field.value.trim();
    if (text === step.text) return;
    if (!text || !await onChange?.({ action: "change", id: step.id, was: step.text, text })) field.value = step.text;
  }
  function leave(e: KeyboardEvent & { currentTarget: HTMLTextAreaElement }) {   // Leaving a field saves it
    if (e.key === "Enter") { e.preventDefault(); e.currentTarget.blur(); }
  }
  async function add(n: number, name: string) {
    const text = (adding[n] ?? "").trim();
    if (text && await onChange?.({ action: "add", text, phase: name || undefined })) adding[n] = "";
  }
</script>

<div class="steps">
  {#each phases as p (p.n)}
    {#if many || p.name}
      <button class="phase" aria-expanded={isOpen(p.n)} disabled={!many || all || editing}
              onclick={() => { opened[p.n] = !isOpen(p.n); }}>
        <span class="pname">{p.name || `Phase ${p.n + 1}`}</span>
        <span class="count">{p.done}/{p.steps.length}</span>
      </button>
    {/if}
    {#if isOpen(p.n)}
      <ul>
        {#each visible(p.steps) as step (step.id)}
          <li class:now={step.status === "in_progress"}>
            <StatusIcon type={step.status === "pending" ? "todo" : step.status} size={16} />
            {#if editing && step.status !== "done"}
              <textarea class="qi" rows="1" value={step.text} maxlength="1000" aria-label={`step: ${step.text}`}
                     onchange={(e) => void rename(step, e.currentTarget)}
                     onkeydown={leave}></textarea>
              <button class="x" disabled={busy} aria-label={`remove step: ${step.text}`} title="Remove"
                      onclick={() => void onChange?.({ action: "remove", id: step.id, was: step.text })}>×</button>
            {:else}
              <div class="what">
                <span class:finished={step.status === "done"}>{step.text}</span>
                {#if step.note === "not checked"}<span class="tag">not checked</span>{/if}
                {#if step.status !== "done"}
                  {#each step.details ?? [] as line}<div class="detail">{line}</div>{/each}
                {/if}
              </div>
            {/if}
          </li>
        {/each}
        {#if editing}
          <li>
            <StatusIcon type="backlog" size={16} label={false} />
            <textarea class="qi" rows="1" placeholder="Add a step" maxlength="1000" bind:value={adding[p.n]}
                   onchange={() => void add(p.n, p.name)}
                   aria-label={p.name ? `add a step to ${p.name}` : "add a step"}
                   onkeydown={leave}></textarea>
            <button class="x" disabled={busy || !(adding[p.n] ?? "").trim()} aria-label="add this step" title="Add"
                    onclick={() => void add(p.n, p.name)}>+</button>
          </li>
        {/if}
      </ul>
    {/if}
  {/each}
</div>

<style>
.steps { display: grid; gap: 2px; min-width: 0; }
.phase { display: flex; align-items: baseline; gap: 8px; width: 100%; padding: 8px 0 4px; font: inherit; font-size: 12.5px;
  font-weight: 600; text-align: left; color: var(--text-2); background: none; border: 0; cursor: pointer; }
.phase:disabled { cursor: default; }
.phase:hover:not(:disabled) { color: var(--text); }
.pname { min-width: 0; overflow-wrap: anywhere; }
.count { margin-left: auto; font-weight: 400; font-variant-numeric: tabular-nums; }
ul { display: grid; margin: 0; padding: 0; list-style: none; }
li { display: flex; align-items: flex-start; gap: 10px; padding: 5px 0; font-size: 13.5px; line-height: 1.45; color: var(--text); }
li :global(svg) { flex: none; width: 16px; height: 16px; margin-top: 2px; fill: none; stroke: currentColor; stroke-width: 2;
  stroke-linecap: round; stroke-linejoin: round; }
li:has(textarea) { align-items: center; }
li:has(textarea) :global(svg) { margin-top: 0; }
.now { font-weight: 600; }
.what { min-width: 0; overflow-wrap: anywhere; }
.finished { color: var(--text-2); }
.detail { font-size: 12.5px; font-weight: 400; color: var(--text-2); }
.tag { margin-left: 6px; padding: 1px 6px; font-size: 11.5px; font-weight: 400; white-space: nowrap; color: var(--text-2);
  border: 1px solid var(--line-strong); border-radius: 6px; }
textarea { flex: 1; min-width: 0; resize: none; line-height: 1.45; field-sizing: content; }
.x { flex: none; width: 28px; height: 28px; padding: 0; font: inherit; font-size: 16px; line-height: 1; cursor: pointer;
  color: var(--text-2); background: none; border: 0; border-radius: 6px; }
.x:hover:not(:disabled) { color: var(--text); background: var(--bg); }
.x:disabled { opacity: .45; cursor: default; }
</style>
