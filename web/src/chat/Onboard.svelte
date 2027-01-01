<!-- Onboard.svelte — the existing CLI setup is ready to use.
Offer project prompts without repeating installation or model setup. -->
<script lang="ts">
import { fetchApi } from "../lib/api";
import { onMount } from "svelte";

let { send = async () => {} }: { send?: (text: string) => Promise<unknown> } = $props();
let examples = $state<string[]>([]);
let plans = $state<{ name: string; title: string; progress: string }[]>([]);   // started here, not finished
let busy = $state(false);

// Only the plan's own file is read, and only when the person clicks.
async function loadPlans() {
  try {
    const r = await fetchApi("/api/v1/plans", { headers: { "X-Aura-App": "1" } });
    if (r.ok) plans = (await r.json())?.plans ?? [];
  } catch { /* the line is optional */ }
}
async function goOn(name: string) {
  if (busy) return;
  busy = true;
  try { await send(`/plan continue ${name}`); } finally { busy = false; }
}

async function loadExamples() {
  try {
    const r = await fetchApi("/api/v1/complete/files?q=", { headers: { "X-Aura-App": "1" } });
    if (!r.ok) return;
    const files = await r.json();
    const paths = (files?.files ?? []).filter((f: string) => !f.startsWith("."));
    examples = paths.slice(0, 3).map((f: string) =>
      `Explain ${f} — what it does and what you'd check before changing it`);
  } catch { /* starter prompts are optional; the composer still works */ }
}

onMount(() => { void loadExamples(); void loadPlans(); });

function useExample(text: string) {
  window.dispatchEvent(new CustomEvent("aura.suggest", { detail: text }));
}
</script>

<section class="onboard" aria-label="new chat">
  <div class="ot">
    <h2>New chat.</h2>
    <p>Say what you need — Aura asks before anything risky, and proves what it claims.</p>
  </div>
  {#each plans as p (p.name)}
    <div class="goon" role="group" aria-label={`unfinished plan ${p.title}`}>
      <span><b>{p.title}</b> <span class="muted">{p.progress}</span></span>
      <button disabled={busy} onclick={() => goOn(p.name)}>Continue it here</button>
    </div>
  {/each}
  {#if examples.length}
    <div class="examples" role="group" aria-label="project starter prompts">
      <div class="sm muted">Start with your project, or type your own below.</div>
      {#each examples as ex}
        <button class="ex" onclick={() => useExample(ex)}>{ex}</button>
      {/each}
    </div>
  {:else}
    <p class="sm muted">Type what you need below.</p>
  {/if}
</section>

<style>
.onboard { max-width: 720px; margin: 28px auto 0; padding: 22px 24px; width: calc(100% - 48px);
  border: 1px solid var(--line); border-radius: var(--r-big); background: var(--raised);
  box-shadow: var(--shadow); }
.ot { margin-bottom: 10px; }
h2 { font: 600 20px/1.25 var(--display); letter-spacing: -.015em; margin: 0 0 6px; }
p { margin: 0; font-size: 13.5px; color: var(--text-2); }
.sm { font-size: 12.5px; }
.muted { color: var(--muted); }
.goon { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px;
  padding: 10px 12px; font-size: 13.5px; border: 1px solid var(--line-2); border-radius: var(--r-card); }
.goon button { flex: none; padding: 6px 12px; font: inherit; font-size: 13px; cursor: pointer; color: var(--text);
  background: none; border: 1px solid var(--line-strong); border-radius: 8px; }
.goon button:hover:not(:disabled) { background: var(--raised-2); }
.examples { display: grid; gap: 4px; }
.ex { background: var(--raised-2); border: 1px solid transparent; border-radius: var(--r-card); padding: 9px 12px;
  text-align: left; cursor: pointer; color: var(--text-2); font: inherit; font-size: 13px;
  transition: border-color var(--t-fast) var(--ease), color var(--t-fast) var(--ease); }
.ex:hover, .ex:focus-visible { border-color: color-mix(in oklch, var(--acc) 40%, transparent); color: var(--text); }
</style>
