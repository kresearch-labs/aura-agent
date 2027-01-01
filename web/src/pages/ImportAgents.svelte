<!-- ImportAgents.svelte — bring settings over from another agent on this computer. Shows
what is there, moves only what is ticked, and leaves the other agent as it is. -->
<script lang="ts">
let { found, post }: { found: any[]; post: (u: string, b: any) => Promise<any> } = $props();

let open = $state("");
let look = $state<any>(null);
let rules = $state<{ text: string; on: boolean }[] | null>(null);
let left = $state(0);
let reading = $state(false);
let readFault = $state("");
let ticked = $state<Record<string, boolean>>({});
let busy = $state(false);
let done = $state<any>(null);

const text = (a: any) => (a?.would_move ?? []).filter((w: any) => !/^(MCP|keys)/.test(w.kind));
const apps = (a: any) => [...new Set((a?.would_move ?? []).filter((w: any) => w.kind.startsWith("MCP")).flatMap((w: any) => w.names ?? []))] as string[];
const keys = (a: any) => (a?.would_move ?? []).filter((w: any) => w.kind.startsWith("keys")).flatMap((w: any) => w.names ?? []) as string[];
const any = $derived(!!look && (text(look).length > 0 || apps(look).length > 0 || keys(look).length > 0));
const items = $derived(["mcp", "keys"].filter((i) => ticked[i]));
const chosen = $derived((rules ?? []).filter((r) => r.on).map((r) => r.text));

async function show(agent: string) {
  if (busy) return;
  if (open === agent) { open = ""; return; }
  busy = true; done = null; look = null; rules = null; readFault = "";
  try {
    const d = await post("/api/v1/safety/import-preview", {});
    look = (d?.agents ?? []).find((a: any) => a.agent === agent) ?? { would_move: [], not_brought: [] };
    ticked = { mcp: apps(look).length > 0, keys: false };
    open = agent;
  } finally { busy = false; }
}
async function read() {
  if (busy) return;
  busy = reading = true; readFault = "";
  try {
    const d = await post("/api/v1/safety/import-rules", { agent: open });
    if (d?.ok) { rules = (d.rules ?? []).map((text: string) => ({ text, on: true })); left = d.left_out ?? 0; }
    else readFault = d?.error || "The rules couldn't be read.";
  } catch { readFault = "Aura didn't answer. Try again."; }
  finally { busy = reading = false; }
}
async function bring() {
  if (busy || !(items.length || chosen.length)) return;
  busy = true;
  try { done = await post("/api/v1/safety/import", { agent: open, items, rules: chosen, confirm: true }); }
  catch { done = { ok: false, error: "Aura didn't answer. Look here again before you retry." }; }
  finally { busy = false; }
}
</script>

<div class="lab">Bring over from another agent</div>
<p>Aura copies only what you tick. The other agent keeps everything as it is.</p>
{#each found as c (c.agent)}
  <div class="agent">
    <div class="head"><b>{c.name}</b>
      <button class="quiet" aria-expanded={open === c.agent} aria-label={`preview ${c.name}`} disabled={busy}
              onclick={() => void show(c.agent)}>{open === c.agent ? "Close" : "See what can come over"}</button></div>
    {#if open === c.agent && look}
      <div class="card" role="region" aria-label="import preview">
        {#if text(look).length}
          <div class="rules" role="group" aria-label="Your rules">
            <span>The rules you wrote for it
              <small>{#if rules}Ticked ones go into your personal Persona, for all work.{:else}Your AI model reads them, about {(look.rules_tokens ?? 0).toLocaleString()} tokens. Then you tick what to keep.{/if}</small></span>
            {#if !rules}
              <div><button class="quiet" disabled={busy} onclick={() => void read()}>{reading ? "Reading…" : "Find my rules"}</button></div>
            {:else if rules.length}
              <div class="list">{#each rules as r}<label><input type="checkbox" bind:checked={r.on} disabled={busy || !!done?.ok} /><span>{r.text}</span></label>{/each}</div>
            {:else}<small>No rules about how you like to work were found there.</small>{/if}
            {#if rules && left}<small>{left} left out: private, or not word for word from the file.</small>{/if}
            {#if readFault}<div class="fault" role="alert">{readFault}</div>{/if}
          </div>
        {/if}
        {#if apps(look).length}
          <label><input type="checkbox" bind:checked={ticked.mcp} disabled={busy || !!done?.ok} />
            <span>Connected apps <small>{apps(look).join(", ")}</small></span></label>
        {/if}
        {#if keys(look).length}
          <label><input type="checkbox" bind:checked={ticked.keys} disabled={busy || !!done?.ok} />
            <span>Keys <small>{keys(look).join(", ")}. Copied into Aura's saved keys, never shown.</small></span></label>
        {/if}
        {#if !any}<p>Nothing here that Aura can bring over.</p>{/if}
        {#each look.not_brought ?? [] as n}<small>Stays there: {n.replace(/ or with aura [^)]*/, "")}</small>{/each}
        {#if any && !done?.ok}
          <div><button class="main" disabled={busy || !(items.length || chosen.length)} onclick={() => void bring()}>{busy ? "Bringing over…" : "Bring over"}</button></div>
        {/if}
        {#if done?.ok}
          <div role="status"><b>Done.</b>{#each done.done ?? [] as line}<small>{line}</small>{/each}</div>
        {:else if done}<div class="fault" role="alert">{done.error || "Nothing was brought over."}</div>{/if}
      </div>
    {/if}
  </div>
{:else}
  <p>No other agent was found on this computer. Aura looks for Claude Code, Codex, Hermes and OpenClaw.</p>
{/each}

<style>
.lab { font-weight: 600; color: var(--text); }
p { margin: 4px 0 8px; color: var(--muted); font-size: 12.5px; }
.agent { padding: 10px 0; border-top: 1px solid var(--line); }
.head { display: flex; align-items: center; justify-content: space-between; gap: 12px; font-size: 13.5px; }
.head b { font-weight: 500; color: var(--text); }
.card { display: grid; gap: 12px; margin-top: 10px; padding: 14px; background: var(--raised-2);
  border: 1px solid var(--line-2); border-radius: var(--r-ctl); }
label { display: flex; gap: 10px; align-items: flex-start; font-size: 13.5px; color: var(--text); cursor: pointer; }
label input { margin-top: 3px; accent-color: var(--acc); }
.rules { display: grid; gap: 8px; font-size: 13.5px; color: var(--text); }
.list { display: grid; gap: 8px; max-height: 280px; overflow-y: auto; }
.list span { overflow-wrap: anywhere; }
small { display: block; margin-top: 2px; color: var(--muted); font-size: 12.5px; overflow-wrap: anywhere; }
button { font: inherit; font-size: 13px; cursor: pointer; border-radius: var(--r-ctl); padding: 6px 12px; }
.quiet { background: none; color: var(--text-2); border: 1px solid var(--line-2); }
.main { background: var(--acc); color: var(--on-acc); border: 0; font-weight: 600; }
button:disabled { opacity: .5; cursor: default; }
button:focus-visible { outline: 2px solid var(--acc); outline-offset: 2px; }
.fault { color: var(--err); font-size: 12.5px; }
</style>
